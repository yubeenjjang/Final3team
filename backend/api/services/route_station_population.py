"""Private STEP 06 station-surroundings population evidence for normalized routes."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timezone
from itertools import pairwise
from math import isfinite
from time import perf_counter
from typing import Any

from api.services.metro_station_access import match_station
from api.services.route_decision_budget import checkpoint
from api.services.route_walk_population import SOURCE, _reading, evaluate_walk_population, map_walk_leg
from api.services.seoul_areas import BOUNDARY_REVIEW_DISTANCE_M, SeoulArea, SeoulAreaCatalog, classify_areas, load_catalog, _lat_lng_scales, _polygon_distance

DEFAULT_AREA_LOOKUP_BUDGET = 8  # provisional; STEP 10 sets the operating budget
DEFAULT_COLLECTION_TIMEOUT_S = 3.0  # provisional within A04's synchronous window


class PopulationCollectionBudgetExceeded(Exception):
    """The combined P/S area target set exceeds the request budget."""


def _target_area_codes(candidates, provider, catalog, stations, *, partial=None, plan=None):
    if plan is None:
        plan = {}
    plan.update(walks=[], points=[], walk_ms=0.0, station_ms=0.0)
    decisions = {}
    mapped_legs = {}
    plan["walk_maps"] = 0

    def area_at(lat, lng):
        key = (lat, lng)
        if key not in decisions:
            decisions[key] = _area_decision(lat, lng, catalog)
        return decisions[key]

    walk_codes = set()
    station_codes = set()
    for candidate in candidates:
        checkpoint()
        legs = candidate.get("legs") or []
        began = perf_counter()
        walks = []
        for leg in legs:
            checkpoint()
            if isinstance(leg, Mapping) and leg.get("mode") == "walk":
                path = leg.get("path")
                key = None
                if isinstance(path, list) and all(isinstance(pt, (list, tuple)) and
                        all(type(v) in (int, float) for v in pt) for pt in path):
                    key = (tuple(map(tuple, path)), repr(leg.get("duration_min")))
                if key is not None and key in mapped_legs:
                    mapped = mapped_legs[key]
                else:
                    mapped = map_walk_leg(leg, catalog)
                    plan["walk_maps"] += 1
                    if key is not None:
                        mapped_legs[key] = mapped
                walk_codes.update(mapped["area_distance_m"])
                walks.append(mapped)
        plan["walks"].append(walks)
        plan["walk_ms"] += (perf_counter() - began) * 1000
        began = perf_counter()
        points = _station_points(candidate, provider, stations)
        plan["points"].append(points)
        if partial is not None:
            complete = bool(walks) and all(w["distance_m"] and w["duration_min"] for w in walks)
            partial.append({
                "candidate_id": candidate.get("candidate_id"),
                "provided_walk_distance_m": round(sum(w["distance_m"] for w in walks), 2) if complete else None,
                "provided_walk_minutes": sum(w["duration_min"] for w in walks) if complete else None,
                "first_access_walk_missing": legs[0].get("mode") != "walk" if legs and provider == "kakao" else None,
                "last_access_walk_missing": legs[-1].get("mode") != "walk" if legs and provider == "kakao" else None,
                "target_points": len(points),
                "matched_points": sum(p.get("status") == "available" for p in points),
                "unmapped_m": [w.get("unmapped_by_reason_m") for w in walks],
            })
        for point in points:
            checkpoint()
            if point.get("status") != "available":
                continue
            code = area_at(point["lat"], point["lng"])
            point["master_area_decision"] = code
            if code == "overlap":
                point["overlap_area_ids"] = _nested_overlap_codes(point["lat"], point["lng"], catalog)
            if point.get("coordinate_is_proxy"):
                point["proxy_area_decision"] = area_at(point["proxy_lat"], point["proxy_lng"])
            if catalog.get(code) is not None:
                station_codes.add(code)
            station_codes.update(point.get("overlap_area_ids") or ())
        plan["station_ms"] += (perf_counter() - began) * 1000
    plan["coordinate_classifications"] = len(decisions)
    return walk_codes, station_codes


def _budget_walk_observation(candidates, planned_walks):
    """Record supplied geometry blocked before any lookup; never count it as observed."""
    summaries = []
    for candidate, walks in zip(candidates, planned_walks, strict=True):
        distance = minutes = 0.0
        for mapped in walks:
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
        checkpoint()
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
    point = (lat, lng)
    classification = classify_areas(lat, lng, catalog.candidates_for(point, point, BOUNDARY_REVIEW_DISTANCE_M))
    if len(classification.auto_areas) == 1:
        return classification.auto_areas[0].code
    if classification.auto_areas:
        return "overlap"
    # The 25 m review margin is not an exclusion when the official station
    # coordinate is strictly inside exactly one official polygon and no other
    # polygon is within that margin. This rule is private to route station P/S.
    nearby = catalog.candidates_for(point, point, BOUNDARY_REVIEW_DISTANCE_M)
    strict = classify_areas(lat, lng, nearby, boundary_margin_m=0.0)
    lat_scale, lng_scale = _lat_lng_scales(lat)
    close = [area for area in nearby if area.polygons and
             min(_polygon_distance(polygon, lat, lng, lat_scale, lng_scale)[0]
                 for polygon in area.polygons) <= BOUNDARY_REVIEW_DISTANCE_M]
    if len(close) == 1 and len(strict.auto_areas) == 1:
        return strict.auto_areas[0].code
    return "boundary" if classification.near_boundary else "outside_observation_areas"


def _nested_overlap_codes(lat: float, lng: float, catalog: SeoulAreaCatalog) -> tuple[str, ...]:
    """Use all official nested regions; never choose one from area size alone."""
    point = (lat, lng)
    areas = classify_areas(lat, lng, catalog.candidates_for(point, point, BOUNDARY_REVIEW_DISTANCE_M)).auto_areas
    if len(areas) != 2 or any(len(area.polygons) != 1 for area in areas):
        return ()
    # The named inner/outer relationships were independently checked against
    # the official CityData catalog. Do not extend this to arbitrary overlaps.
    official_nested = {
        frozenset(("POI088", "POI009")),
        frozenset(("POI130", "POI009")),
        frozenset(("POI047", "POI004")),
    }
    if frozenset(area.code for area in areas) not in official_nested:
        return ()
    def contained(inner: SeoulArea, outer: SeoulArea) -> bool:
        lat_scale, lng_scale = _lat_lng_scales(lat)
        outer_polygon = outer.polygons[0]
        checks = []
        for ring in inner.polygons[0]:
            checks.extend(ring)
            checks.extend(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in pairwise(ring))
        return all(_polygon_distance(outer_polygon, y, x, lat_scale, lng_scale)[0] == 0.0
                   for y, x in checks)
    if not (contained(areas[0], areas[1]) or contained(areas[1], areas[0])):
        return ()
    return tuple(sorted(area.code for area in areas))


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
    planned_points: Sequence[list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Equal-weight fresh station observations; no route score or response mutation."""
    catalog = catalog or load_catalog()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    planned = []
    needed: dict[str, SeoulArea] = {}
    for index, candidate in enumerate(candidates):
        checkpoint()
        points = planned_points[index] if planned_points is not None else _station_points(candidate, provider, stations)
        for point in points:
            if point["status"] != "available":
                point.pop("proxy_lat", None)
                point.pop("proxy_lng", None)
                point["loss_reason"] = "station_match_failed"
                continue
            if point.get("coordinate_is_proxy"):
                lat, lng = point.pop("proxy_lat"), point.pop("proxy_lng")
                proxy_area = point.get("proxy_area_decision") or _area_decision(lat, lng, catalog)
                point["proxy_area_decision"] = proxy_area
            else:
                proxy_area = None
            master_area = point.get("master_area_decision") or _area_decision(point["lat"], point["lng"], catalog)
            point["master_area_decision"] = master_area
            if proxy_area is not None:
                point["proxy_master_area_differs"] = proxy_area != master_area
            overlap_ids = point.get("overlap_area_ids")
            if master_area == "overlap" and overlap_ids is None:
                overlap_ids = _nested_overlap_codes(point["lat"], point["lng"], catalog)
                point["overlap_area_ids"] = overlap_ids
            area = catalog.get(master_area)
            if overlap_ids:
                if selected_area_codes is not None and any(code not in selected_area_codes for code in overlap_ids):
                    point.update(status="unknown", reason="area_not_selected", loss_reason="area_not_selected")
                    continue
                for code in overlap_ids:
                    needed[code] = catalog.get(code)
                continue
            if area is None:
                point.update(status="unknown" if master_area != "outside_observation_areas" else "unsupported",
                             reason="ambiguous_area" if master_area != "outside_observation_areas" else master_area,
                             loss_reason=master_area)
                continue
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
            overlap_ids = point.get("overlap_area_ids")
            if overlap_ids and point.get("loss_reason") != "area_not_selected":
                evidence = [(code, *_reading(readings.get(code), now)) for code in overlap_ids]
                if all(score is not None for _, _, _, _, score in evidence):
                    # One station point remains one observation. The maximum is
                    # conservative when nested official regions disagree.
                    chosen = max(evidence, key=lambda row: row[4])
                    point["area_id"] = chosen[0]
                    point["area_ids"] = list(overlap_ids)
                    point["level_range"] = sorted({row[2] for row in evidence})
                    point["mapping_resolution"] = "nested_overlap_conservative"
                else:
                    point.update(status="unknown", reason="overlap_reading_incomplete", loss_reason="overlap")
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
            counted_same_area_in_walk = any(
                (code, stamp) in counted_walk
                for code in point.get("area_ids", [point["area_id"]]))
            if key in seen or counted_same_area_in_walk:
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
    started = perf_counter()
    catalog = catalog or load_catalog()
    partial = diagnostics.get("probe_partial", []) if diagnostics is not None else None
    plan = {}
    walk_codes, station_codes = _target_area_codes(candidates, provider, catalog, stations, partial=partial, plan=plan)
    checkpoint()
    stages = {k: v for k, v in plan.items() if k not in ("walks", "points")}
    stages.update(station_batches=len(candidates), planning_ms=(perf_counter() - started) * 1000,
                  collection_ms=0.0, aggregation_ms=0.0, cleanup_ms=0.0)
    if diagnostics is not None:
        diagnostics["planning_ms"] = stages["planning_ms"]
        diagnostics["stages"] = stages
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
            diagnostics["walk_observation"] = _budget_walk_observation(candidates, plan["walks"])
        raise PopulationCollectionBudgetExceeded("combined walk/station area budget exceeded")
    remaining = timeout_s - (perf_counter() - started)
    if remaining <= 0:
        if diagnostics is not None:
            diagnostics["status"] = "timeout"
            diagnostics["timeout_evidence"] = {"diagnostic_only": True, "geometry": partial, "areas": {}}
        raise TimeoutError("walk/station planning exceeded collection timeout")
    tasks: dict[str, asyncio.Task[Any]] = {}

    readings = {}
    intervals = []

    async def collect(area):
        began = perf_counter()
        try:
            value = await get_area(area)
            readings[area.code] = value
            return value
        finally:
            end = perf_counter()
            intervals.append((began, end))
            stages.setdefault("area_ms", {})[area.code] = (end - began) * 1000

    async def shared_get(area: SeoulArea):
        if area.code not in targets:
            raise PopulationCollectionBudgetExceeded("unplanned area lookup")
        if area.code not in tasks:
            tasks[area.code] = asyncio.create_task(collect(area))
            if diagnostics is not None:
                diagnostics["area_lookup_count"] += 1
        return await asyncio.shield(tasks[area.code])

    collecting = perf_counter()
    try:
        async with asyncio.timeout(remaining):
            # Let the per-area evaluators classify individual failures.
            await asyncio.gather(*(shared_get(catalog.get(code)) for code in sorted(targets)),
                                 return_exceptions=True)
            reference = now or datetime.now(timezone.utc)
            if diagnostics is not None:
                diagnostics["evaluated_at"] = reference.isoformat()
            walk = await evaluate_walk_population(candidates, shared_get, provider=provider, catalog=catalog,
                                                  now=reference, selected_area_codes=targets, planned_walks=plan["walks"])
            station = await evaluate_station_population(candidates, shared_get, provider=provider,
                                                        walk_evidence=walk, catalog=catalog,
                                                        stations=stations, now=reference,
                                                        selected_area_codes=targets, planned_points=plan["points"])
        aggregating = perf_counter()
        stages["collection_ms"] = (aggregating - collecting) * 1000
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
        stages["aggregation_ms"] = (perf_counter() - aggregating) * 1000
        return walk, station
    except TimeoutError:
        stages["collection_ms"] = (perf_counter() - collecting) * 1000
        if diagnostics is not None:
            diagnostics["status"] = "timeout"
        raise
    finally:
        cleaning = perf_counter()
        pending = [task for task in tasks.values() if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        stages["cleanup_ms"] = (perf_counter() - cleaning) * 1000
        # Concurrent API waits overlap. Count their union once, including cache lookups.
        last_end = collecting
        stages["api_wait_ms"] = 0.0
        for begin, end in sorted(intervals):
            stages["api_wait_ms"] += max(0.0, end - max(begin, last_end)) * 1000
            last_end = max(last_end, end)
        if diagnostics is not None and diagnostics.get("status") == "timeout":
            reference = now or datetime.now(timezone.utc)
            diagnostics["timeout_evidence"] = {
                "diagnostic_only": True, "geometry": partial,
                "areas": {code: dict(zip(("status", "level", "observed_at"), _reading(value, reference)[:3]))
                          for code, value in readings.items()},
                "candidates": [
                    {"candidate_id": candidate.get("candidate_id"),
                     "walk_area_m": [leg["area_distance_m"] for leg in walks],
                     "station_areas": [point.get("master_area_decision") for point in points]}
                    for candidate, walks, points in zip(candidates, plan["walks"], plan["points"], strict=True)
                ],
            }
