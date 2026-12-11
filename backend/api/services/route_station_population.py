"""Private STEP 06 station-surroundings population evidence for normalized routes."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timezone
from math import isfinite
from time import monotonic
from typing import Any

from api.services.metro_station_access import match_station
from api.services.route_walk_population import SOURCE, _reading, evaluate_walk_population, map_walk_leg
from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog, classify_areas, load_catalog

DEFAULT_AREA_LOOKUP_BUDGET = 8  # provisional; STEP 10 sets the operating budget
DEFAULT_COLLECTION_TIMEOUT_S = 2.0  # provisional within A04's synchronous window


class PopulationCollectionBudgetExceeded(Exception):
    """The combined P/S area target set exceeds the request budget."""


def _target_area_codes(candidates, provider, catalog, stations):
    walk_codes = set()
    station_codes = set()
    for candidate in candidates:
        for leg in candidate.get("legs") or []:
            if isinstance(leg, Mapping) and leg.get("mode") == "walk":
                walk_codes.update(map_walk_leg(leg, catalog)["area_distance_m"])
        for point in _station_points(candidate, provider, stations):
            if point.get("status") != "available":
                continue
            matched = classify_areas(point["lat"], point["lng"], catalog.areas).auto_areas
            if len(matched) == 1:
                station_codes.add(matched[0].code)
    return walk_codes, station_codes


def _budget_walk_observation(candidates, catalog):
    """Record supplied geometry blocked before any lookup; never count it as observed."""
    summaries = []
    for candidate in candidates:
        distance = minutes = 0.0
        for leg in candidate.get("legs") or []:
            if not isinstance(leg, Mapping) or leg.get("mode") != "walk":
                continue
            mapped = map_walk_leg(leg, catalog)
            if not mapped["distance_m"] or not mapped["duration_min"]:
                continue
            covered = sum(mapped["area_distance_m"].values())
            distance += covered
            minutes += mapped["duration_min"] * covered / mapped["distance_m"]
        summaries.append({"candidate_id": candidate.get("candidate_id"), "status": "budget_exceeded",
                          "budget_blocked_distance_m": round(distance, 2),
                          "budget_blocked_minutes": round(minutes, 2)})
    return summaries


def _endpoint(value: object) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    lat, lng = value
    if (isinstance(lat, bool) or isinstance(lng, bool)
            or not isinstance(lat, (int, float)) or not isinstance(lng, (int, float))
            or not isfinite(lat) or not isfinite(lng)):
        return None
    return float(lat), float(lng)


def _station_points(candidate: Mapping[str, Any], provider: str, stations: tuple[dict[str, Any], ...] | None):
    points = []
    for index, leg in enumerate(candidate.get("legs") or []):
        if not isinstance(leg, Mapping) or leg.get("mode") != "subway":
            continue
        stops = leg.get("stops")
        if not isinstance(stops, list) or len(stops) < 2:
            points.extend({"leg_index": index, "role": role, "status": "unknown", "reason": "missing_stop_sequence"}
                          for role in ("board", "alight"))
            continue
        path = leg.get("path")
        for role, stop, side in (("board", stops[0], 0), ("alight", stops[-1], -1)):
            point = {"leg_index": index, "role": role}
            if not isinstance(stop, Mapping):
                point.update(status="unknown", reason="missing_station_name")
                points.append(point)
                continue
            target = dict(stop)
            method = "provided_stop_coordinates"
            if provider == "kakao":
                endpoint = _endpoint(path[side]) if isinstance(path, list) and path else None
                if endpoint is None:
                    point.update(status="unknown", reason="missing_path_endpoint", match_method="path_endpoint")
                    points.append(point)
                    continue
                target["lat"], target["lng"] = endpoint
                point["proxy_lat"], point["proxy_lng"] = endpoint
                method = "path_endpoint"
            point["match_method"] = method
            point["coordinate_is_proxy"] = method == "path_endpoint"
            matched = match_station(target, leg.get("line"), stations)
            point.update(matched)
            if matched["status"] == "matched":
                point["status"] = "available"
            else:
                point["status"] = "unknown"
            points.append(point)
    return points


def _area_decision(lat: float, lng: float, catalog: SeoulAreaCatalog) -> str:
    classification = classify_areas(lat, lng, catalog.areas)
    if len(classification.auto_areas) == 1:
        return classification.auto_areas[0].code
    if classification.auto_areas:
        return "overlap"
    return "boundary" if classification.near_boundary else "outside_observation_areas"


async def evaluate_station_population(
    candidates: Sequence[Mapping[str, Any]],
    get_area: Callable[[SeoulArea], Awaitable[Any]],
    *,
    provider: str,
    walk_evidence: Sequence[Mapping[str, Any]] = (),
    catalog: SeoulAreaCatalog | None = None,
    stations: tuple[dict[str, Any], ...] | None = None,
    now: datetime | None = None,
    selected_area_codes: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Equal-weight fresh station observations; no route score or response mutation."""
    catalog = catalog or load_catalog()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    planned = []
    needed: dict[str, SeoulArea] = {}
    for candidate in candidates:
        points = _station_points(candidate, provider, stations)
        for point in points:
            if point["status"] != "available":
                point.pop("proxy_lat", None)
                point.pop("proxy_lng", None)
                point["loss_reason"] = "station_match_failed"
                continue
            if point.get("coordinate_is_proxy"):
                proxy_area = _area_decision(point.pop("proxy_lat"), point.pop("proxy_lng"), catalog)
                point["proxy_area_decision"] = proxy_area
            else:
                proxy_area = None
            master_area = _area_decision(point["lat"], point["lng"], catalog)
            point["master_area_decision"] = master_area
            if proxy_area is not None:
                point["proxy_master_area_differs"] = proxy_area != master_area
            classification = classify_areas(point["lat"], point["lng"], catalog.areas)
            if len(classification.auto_areas) != 1:
                point.update(status="unknown" if master_area != "outside_observation_areas" else "unsupported",
                             reason="ambiguous_area" if master_area != "outside_observation_areas" else master_area,
                             loss_reason=master_area)
                continue
            area = classification.auto_areas[0]
            point["area_id"] = area.code
            if selected_area_codes is not None and area.code not in selected_area_codes:
                point.update(status="unknown", reason="area_not_selected", loss_reason="area_not_selected")
            else:
                needed[area.code] = area
        planned.append((candidate.get("candidate_id"), points))

    fetch_failed = object()

    async def fetch(code: str, area: SeoulArea):
        try:
            return code, await get_area(area)
        except Exception:
            return code, fetch_failed

    readings = dict(await asyncio.gather(*(fetch(code, area) for code, area in needed.items())))
    walk_by_candidate = {item.get("candidate_id"): item for item in walk_evidence}
    results = []
    for candidate_id, points in planned:
        walk = walk_by_candidate.get(candidate_id, {})
        counted_walk = {(item.get("area_id"), item.get("observed_at")) for item in walk.get("areas", [])
                        if item.get("status") == "available" and item.get("estimated_minutes", 0) > 0}
        seen: set[tuple[Any, ...]] = set()
        fresh_count = deduplicated_count = 0
        scores = []
        for point in points:
            if "area_id" not in point or point.get("loss_reason") == "area_not_selected":
                continue
            raw = readings.get(point["area_id"])
            status, level, stamp, score = _reading(raw, now)
            point.update(status=status, level=level, observed_at=stamp, source=SOURCE)
            if score is None:
                loss_reason = ("api_failure" if raw is fetch_failed else
                               "stale_observation" if status == "stale" else "invalid_observation")
                point.update(reason=loss_reason, loss_reason=loss_reason)
                continue
            fresh_count += 1
            key = (point["station_id"], point["line"], point["area_id"], stamp)
            if key in seen or (point["area_id"], stamp) in counted_walk:
                point.update(status="deduplicated", reason="repeated_station_observation" if key in seen else "counted_in_walk")
                deduplicated_count += 1
            else:
                scores.append(score)
            seen.add(key)
        total = len(points)
        station_matches = sum(1 for point in points if point.get("station_id"))
        failures = total - station_matches
        loss_counts = {reason: sum(point.get("loss_reason") == reason for point in points)
                       for reason in ("station_match_failed", "outside_observation_areas", "boundary",
                                      "overlap", "area_not_selected", "api_failure",
                                      "stale_observation", "invalid_observation")}
        match_failure_reasons = {reason: sum(point.get("reason") == reason and
                                             point.get("loss_reason") == "station_match_failed"
                                             for point in points)
                                 for reason in ("missing_stop_sequence", "missing_station_name",
                                                "missing_path_endpoint", "missing_station_coordinates",
                                                "no_station_match", "multiple_station_matches")}
        status = ("available" if scores else "deduplicated" if deduplicated_count else
                  "stale" if any(point["status"] == "stale" for point in points) else
                  "unknown" if any(point["status"] == "unknown" for point in points) else
                  "unsupported" if points else "not_applicable")
        results.append({"candidate_id": candidate_id, "status": status,
                        "target_point_count": total, "station_match_count": station_matches,
                        "station_match_failure_count": failures,
                        "station_match_rate": round(station_matches / total, 4) if total else None,
                        "fresh_observation_count": fresh_count,
                        "population_observation_rate": round(fresh_count / total, 4) if total else None,
                        "observation_loss_point_count": loss_counts,
                        "station_match_failure_reason_count": match_failure_reasons,
                        "proxy_master_area_difference_count": sum(
                            point.get("proxy_master_area_differs", False) for point in points),
                        "deduplicated_count": deduplicated_count, "scored_point_count": len(scores),
                        "s_partial_score": round(sum(scores) / len(scores), 2) if scores else None,
                        "points": points})
    return results


async def evaluate_walk_and_station_population(
    candidates: Sequence[Mapping[str, Any]],
    get_area: Callable[[SeoulArea], Awaitable[Any]],
    *,
    provider: str,
    catalog: SeoulAreaCatalog | None = None,
    stations: tuple[dict[str, Any], ...] | None = None,
    now: datetime | None = None,
    max_area_lookups: int = DEFAULT_AREA_LOOKUP_BUDGET,
    timeout_s: float = DEFAULT_COLLECTION_TIMEOUT_S,
    diagnostics: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Bound and share P/S service lookups; cancel unfinished tasks on timeout.

    A service lookup may hit its 60-second cache. ``area_lookup_count`` counts
    get_area invocations, not actual external supplier calls.
    """
    if isinstance(max_area_lookups, bool) or not isinstance(max_area_lookups, int) or max_area_lookups < 0:
        raise ValueError("max_area_lookups must be nonnegative")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be positive and finite")
    started = monotonic()
    catalog = catalog or load_catalog()
    walk_codes, station_codes = _target_area_codes(candidates, provider, catalog, stations)
    targets = walk_codes | station_codes
    if diagnostics is not None:
        diagnostics.update(target_area_count=len(targets), area_lookup_count=0,
                           selected_area_count=len(targets), excluded_area_count=0,
                           max_area_lookups=max_area_lookups, timeout_s=timeout_s,
                           status="planned")
        diagnostics.setdefault("external_api_call_count", None)
        diagnostics.setdefault("cache_hit_count", 0)
        diagnostics.setdefault("shared_inflight_count", 0)
    if len(targets) > max_area_lookups:
        if diagnostics is not None:
            diagnostics["status"] = "budget_exceeded"
            diagnostics["walk_observation"] = _budget_walk_observation(candidates, catalog)
        raise PopulationCollectionBudgetExceeded("combined walk/station area budget exceeded")
    remaining = timeout_s - (monotonic() - started)
    if remaining <= 0:
        if diagnostics is not None:
            diagnostics["status"] = "timeout"
        raise TimeoutError("walk/station planning exceeded collection timeout")
    tasks: dict[str, asyncio.Task[Any]] = {}

    async def shared_get(area: SeoulArea):
        if area.code not in targets:
            raise PopulationCollectionBudgetExceeded("unplanned area lookup")
        if area.code not in tasks:
            tasks[area.code] = asyncio.create_task(get_area(area))
            if diagnostics is not None:
                diagnostics["area_lookup_count"] += 1
        return await asyncio.shield(tasks[area.code])

    try:
        async with asyncio.timeout(remaining):
            walk = await evaluate_walk_population(candidates, shared_get, provider=provider, catalog=catalog,
                                                  now=now, selected_area_codes=targets)
            station = await evaluate_station_population(candidates, shared_get, provider=provider,
                                                        walk_evidence=walk, catalog=catalog,
                                                        stations=stations, now=now,
                                                        selected_area_codes=targets)
        if diagnostics is not None:
            diagnostics["status"] = "complete"
            diagnostics["walk_observation"] = [
                {key: item[key] for key in ("candidate_id", "distance_coverage", "time_coverage",
                                             "loss_distance_m", "loss_minutes", "mapping_balance_error_m",
                                             "unquantified_missing_walk_count")}
                for item in walk]
            diagnostics["station_observation"] = [
                {key: item[key] for key in ("candidate_id", "target_point_count", "station_match_rate",
                                             "population_observation_rate", "observation_loss_point_count",
                                             "proxy_master_area_difference_count")}
                for item in station]
            by_station = {item["candidate_id"]: item for item in station}
            candidate_areas = []
            observed_sets = []
            for item in walk:
                candidate_id = item["candidate_id"]
                station_item = by_station.get(candidate_id, {})
                areas: dict[str, dict[str, Any]] = defaultdict(lambda: {
                    "walk_distance_m": 0.0, "walk_minutes": 0.0,
                    "observed_walk_distance_m": 0.0, "observed_walk_minutes": 0.0,
                    "station_target_points": 0, "station_fresh_points": 0,
                    "station_scored_points": 0, "station_loss_points": {},
                    "walk_status": None, "walk_loss_reason": None,
                })
                observed = set()
                for area in item.get("areas", []):
                    code = area.get("area_id")
                    if not isinstance(code, str):
                        continue
                    target = areas[code]
                    target["walk_status"] = area.get("status")
                    target["walk_loss_reason"] = area.get("loss_reason")
                    target["walk_distance_m"] += area.get("distance_m", 0.0)
                    target["walk_minutes"] += area.get("estimated_minutes", 0.0)
                    if area.get("status") == "available":
                        target["observed_walk_distance_m"] += area.get("distance_m", 0.0)
                        target["observed_walk_minutes"] += area.get("estimated_minutes", 0.0)
                        observed.add(code)
                for point in station_item.get("points", []):
                    code = point.get("area_id")
                    if not isinstance(code, str):
                        continue
                    target = areas[code]
                    target["station_target_points"] += 1
                    if point.get("loss_reason"):
                        reason = point["loss_reason"]
                        target["station_loss_points"][reason] = target["station_loss_points"].get(reason, 0) + 1
                    if point.get("status") in ("available", "deduplicated"):
                        target["station_fresh_points"] += 1
                        observed.add(code)
                    if point.get("status") == "available":
                        target["station_scored_points"] += 1
                candidate_areas.append({
                    "candidate_id": candidate_id,
                    "provided_walk_distance_m": item.get("provided_walk_distance_m"),
                    "provided_walk_minutes": item.get("provided_walk_minutes"),
                    "observed_walk_distance_m": item.get("observed_walk_distance_m"),
                    "observed_walk_minutes": item.get("observed_walk_minutes"),
                    "P_distance_rate": item.get("distance_coverage"),
                    "P_time_rate": item.get("time_coverage"),
                    "station_target_points": station_item.get("target_point_count"),
                    "station_fresh_points": station_item.get("fresh_observation_count"),
                    "station_scored_points": station_item.get("scored_point_count"),
                    "S_rate": station_item.get("population_observation_rate"),
                    "walk_loss_distance_m": item.get("loss_distance_m"),
                    "walk_loss_minutes": item.get("loss_minutes"),
                    "station_loss_points": station_item.get("observation_loss_point_count"),
                    "areas": [{"area_id": code, **{key: round(value, 2) if isinstance(value, float) else value
                                                    for key, value in values.items()}}
                              for code, values in sorted(areas.items())],
                })
                observed_sets.append(observed)
            common = set.intersection(*observed_sets) if observed_sets else set()
            for item, observed in zip(candidate_areas, observed_sets, strict=True):
                item["common_observed_area_codes"] = sorted(observed & common)
                item["individual_observed_area_codes"] = sorted(observed - common)
            diagnostics["candidate_area_observation"] = candidate_areas
            diagnostics["common_observed_area_codes"] = sorted(common)
            gaps = {}
            for key in ("P_time_rate", "P_distance_rate", "S_rate"):
                values = [item[key] for item in candidate_areas if isinstance(item[key], (int, float))]
                gaps[key] = (round(max(values) - min(values), 4)
                             if values and len(values) == len(candidate_areas) else None)
            diagnostics["coverage_gap"] = gaps
        return walk, station
    except TimeoutError:
        if diagnostics is not None:
            diagnostics["status"] = "timeout"
        raise
    finally:
        pending = [task for task in tasks.values() if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
