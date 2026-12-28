"""Compare CityData around verified festival-side stops, independently of v2."""

import asyncio
from datetime import datetime
from math import isfinite
from math import ceil, cos, radians, hypot
from time import perf_counter
from collections.abc import Awaitable, Callable
from threading import Lock

from api.providers.route_base import KST
from api.services import metro_map, seoul_crowd
from api.services.bus_route_link_map import BusRouteLinkCatalog
from api.services.route_nearby_facility import (
    festival_walk_failure, has_verified_festival_walk, identify_facility, nearby_facilities,
)
from api.services.route_station_population import _nested_overlap_codes
from api.services.route_decision_budget import checkpoint, decision_budget, remaining_seconds
from api.services.route_step46_open_data import audit_sdot_bundle, resolve_sdot_locations_path, resolve_step45_dir
from api.services.route_step47_multisource_selection import evaluate_sdot_walk_proxy, compare_subway_exposure
from api.services.route_time_demand_experiment import boarding_windows

AREA_LIMIT = 8
LEVELS = ("여유", "보통", "약간 붐빔", "붐빔")
_AUXILIARY_TIMEOUT_S = 0.30
_SELECTION_RESERVE_S = 0.10
_AUXILIARY_LOCK = Lock()


def _run_auxiliary(candidates, rows, departure_at, deadline):
    # A timed-out executor call can finish warming its caches, but cannot pile up.
    if not _AUXILIARY_LOCK.acquire(blocking=False):
        return {"status": "unobserved", "reason": "auxiliary_busy"}
    try:
        with decision_budget(deadline):
            checkpoint()
            return _auxiliary_evidence(candidates, rows, departure_at)
    finally:
        _AUXILIARY_LOCK.release()


async def _bounded_auxiliary(candidates, rows, departure_at):
    from time import monotonic

    duration = min(_AUXILIARY_TIMEOUT_S, remaining_seconds() - _SELECTION_RESERVE_S)
    if duration <= 0:
        return {"status": "unobserved", "reason": "auxiliary_budget_unavailable"}
    try:
        async with asyncio.timeout(duration):
            return await asyncio.to_thread(_run_auxiliary, candidates, rows, departure_at,
                                           monotonic() + duration)
    except TimeoutError:
        return {"status": "unobserved", "reason": "auxiliary_timeout"}
    except Exception:
        return {"status": "unobserved", "reason": "auxiliary_unavailable"}


def _valid_minutes(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and isfinite(value) and value > 0)


def _decision(rows, fastest, reason, winner=None, *, tied=False):
    return {
        "status": "insufficient" if winner is None else ("tied" if tied else "recommended"),
        "reason": reason, "fastest_min": fastest,
        "recommended_candidate_id": winner["candidate_id"] if winner else None,
        "crowd_advantage": winner is not None and not tied,
        "source": "서울시 실시간 도시데이터",
        "evaluations": rows,
    }


def _rank(rows, fastest):
    observed = [row for row in rows if row["level"] is not None]
    facilities = {(r["facility"]["mode"], r["facility"]["facility_id"]) for r in observed}
    if len(facilities) < 2:
        return _decision(rows, fastest, "insufficient_observed_facilities")
    if len({r["area_code"] for r in observed}) < 2:
        return _decision(rows, fastest, "same_area")
    best = min(observed, key=lambda row: (LEVELS.index(row["level"]), row["duration_min"]))
    if all(row["level"] == best["level"] for row in observed):
        return _decision(rows, fastest, "same_level_duration_only", best, tied=True)
    return _decision(rows, fastest, "lowest_level_then_duration", best)


def recheck_freshness(decision: dict) -> dict:
    """A 60-second route replay can cross the 45-minute observation boundary."""
    if decision.get("status") not in ("recommended", "tied"):
        return decision
    now = datetime.now(KST)
    try:
        valid_until = datetime.fromisoformat(decision["valid_until"])
        if valid_until.tzinfo is None or now >= valid_until:
            return _decision(decision.get("evaluations", []), decision.get("fastest_min"), "decision_expired")
    except (KeyError, TypeError, ValueError):
        # Older in-memory decisions have no expiry; stored decisions must have one.
        if "decided_at" in decision or "valid_until" in decision:
            return _decision(decision.get("evaluations", []), decision.get("fastest_min"), "decision_expired")
    rows = []
    changed = False
    for row in decision.get("evaluations", []):
        if row.get("level") is not None:
            try:
                observed = datetime.fromisoformat(row["observed_at"])
                stale = now - observed > seoul_crowd._STALE_AFTER
            except (TypeError, ValueError, KeyError):
                stale = True
            if stale:
                row = {**row, "level": None, "reason": "stale"}
                changed = True
        rows.append(row)
    return _rank(rows, decision.get("fastest_min")) if changed else decision


_AREA_MAP_CACHE: dict[tuple[int, float, float], tuple] = {}
CONGESTED_LEVELS = ("약간 붐빔", "붐빔")


_SDOT_AUDIT_CACHE: dict[tuple[str, str], dict] = {}


def _cached_sdot_audit(directory, locations) -> dict:
    key = (str(directory), str(locations))
    cached = _SDOT_AUDIT_CACHE.get(key)
    if cached is not None:
        return cached
    built = audit_sdot_bundle(directory, locations)
    if len(_SDOT_AUDIT_CACHE) >= 8:
        _SDOT_AUDIT_CACHE.clear()
    _SDOT_AUDIT_CACHE[key] = built
    return built


def _auxiliary_evidence(candidates, rows, departure_at):
    """Compare only connected, duration-eligible routes; keep evidence scopes separate."""
    connected = {row["candidate_id"]: row for row in rows
                 if row.get("reason") in ("observed", "outside_observed_area", "unobserved_facility")
                 and row.get("festival_walk_verified") is True}
    comparable = [candidate for candidate in candidates if candidate.get("candidate_id") in connected]
    if len(comparable) < 2 or departure_at is None or departure_at.utcoffset() is None:
        return {"status": "unobserved", "reason": "insufficient_connected_or_timed_candidates"}
    directory, locations = resolve_step45_dir(), resolve_sdot_locations_path()
    sensor_candidates = []
    for candidate in comparable:
        row = connected[candidate["candidate_id"]]
        facility = row["facility"]
        sensor_candidates.append({"candidate_id": candidate["candidate_id"],
                                  "modes": ["walk"],
                                  "walk_points": [[facility["lat"], facility["lng"]]]})
    sdot = evaluate_sdot_walk_proxy(sensor_candidates, departure_at=departure_at,
                                    step45_dir=directory, sdot_locations_path=locations)
    if sdot.get("details"):
        try:
            files = _cached_sdot_audit(directory, locations)["files"]
            observed_until = max(row["sensor_time_max"] for row in files if row.get("sensor_time_max"))
            sdot["observed_until"] = observed_until.replace("_", "T") + "+09:00"
            sdot["age_days"] = max(0, (datetime.now(KST) - datetime.strptime(
                observed_until, "%Y-%m-%d_%H:%M:%S").replace(tzinfo=KST)).days)
        except (OSError, ValueError, KeyError):
            sdot["reason"] = "sdot_observation_time_unavailable"
            sdot["candidate_id"] = None
    sdot["time_scope"] = "historical_same_day_kind_hour_not_live"
    timed_modes = [
        _boarding_times_verified(candidate, departure_at, allow_estimated=True)
        for candidate in comparable
    ]
    all_timed = all(mode is not None for mode in timed_modes)
    subway = (compare_subway_exposure(comparable, departure_at=departure_at,
                                      timing_verified=True, step45_dir=directory)
              if all_timed else
              {"candidate_id": None, "reason": "boarding_timing_unverified",
               "compared_ids": [], "scope": "subway_multi_leg_exposure"})
    if all_timed:
        subway["timing_mode"] = (
            "explicit_boarding_at"
            if all(mode == "explicit" for mode in timed_modes)
            else "estimated_from_leg_durations"
        )
    return {"status": "evaluated", "sdot": sdot, "subway": subway,
            "connected_ids": sorted(connected)}


_MAX_WAIT_MIN = 5


def _boarding_times_verified(candidate, departure_at, *, allow_estimated: bool = False) -> str | None:
    """Verify explicit boarding_at or safe 30-min slot invariance from leg durations."""
    windows = boarding_windows(candidate, departure_at=departure_at)
    if not windows:
        return None
    legs = candidate.get("legs") or []
    has_any_explicit = any(isinstance(legs[w["leg_index"]].get("boarding_at"), str) for w in windows)
    if not allow_estimated or has_any_explicit:
        for window in windows:
            if "start" not in window:
                return None
            raw = legs[window["leg_index"]].get("boarding_at")
            if not isinstance(raw, str):
                return None
            try:
                actual = datetime.fromisoformat(raw)
                expected = datetime.fromisoformat(window["start"])
                if actual.utcoffset() is None or abs((actual - expected).total_seconds()) > 60:
                    return None
            except ValueError:
                return None
        return "explicit"
    from datetime import timedelta
    for window in windows:
        if "start" not in window:
            return None
        idx = window["leg_index"]
        try:
            expected = datetime.fromisoformat(window["start"])
        except ValueError:
            return None
        for prev in legs[:idx]:
            if not _valid_minutes(prev.get("duration_min")):
                return None
        max_expected = expected + timedelta(minutes=_MAX_WAIT_MIN)
        if expected.hour != max_expected.hour or (expected.minute // 30) != (max_expected.minute // 30):
            return None
    return "estimated"


def _auxiliary_decision(rows, fastest, evidence):
    """Select within a comparable scope and keep other scopes as separate evidence."""
    if evidence.get("status") != "evaluated":
        return None
    ids = set(evidence["connected_ids"])
    eligible = {row["candidate_id"] for row in rows if row.get("reason") not in
                ("invalid_duration", "detour_exceeded", "facility_unverified")}
    if ids != eligible:
        return None
    sdot, subway = evidence["sdot"], evidence["subway"]
    sdot_id = sdot.get("candidate_id") if set(sdot.get("compared_ids", [])) == ids else None
    subway_id = subway.get("candidate_id") if set(subway.get("compared_ids", [])) == ids else None
    winner_id = sdot_id or subway_id
    if winner_id is None:
        return None
    winner = next(row for row in rows if row["candidate_id"] == winner_id)
    basis = "historical_sdot_facility_point" if sdot_id else "historical_subway_onboard"
    result = _decision(rows, fastest, basis, winner)
    result.update(selection_basis=basis, evidence_scope=basis,
                  source="서울시 S-DoT 과거 센서 인파" if sdot_id else (
                      "서울교통공사 과거 차내 혼잡도 (예상 승차 시각 기준)"
                      if subway.get("timing_mode") == "estimated_from_leg_durations"
                      else "서울교통공사 과거 차내 혼잡도"
                  ),
                  observation_scope="시설 인근 센서 지점의 동일 요일·시간대 상대 변화" if sdot_id
                  else "승차역·호선·방향·시간대별 차내 혼잡 노출",
                  crowd_advantage=True)
    if sdot_id:
        result["observed_until"] = sdot.get("observed_until")
        result["sensor_distance_m"] = sdot.get("details", {}).get(winner_id, {}).get("distance_m")
        if subway_id and subway_id != sdot_id:
            result["conflicting_subway_candidate_id"] = subway_id
            result["evidence_conflict"] = "historical_onboard_prefers_other_route"
            result["observation_scope"] += "; 다른 경로의 차내 혼잡 노출이 더 낮음"
    return result


def _walk_congested_distance(candidate: dict, trip: str, congested_codes: set[str]) -> tuple[float, float] | None:
    """Observed congested and total festival-side walking distance in metres."""
    if not congested_codes:
        return None
    legs = candidate.get("legs")
    if not isinstance(legs, list) or not legs:
        return None
    walk = legs[-1] if trip == "visit" else legs[0]
    if not isinstance(walk, dict) or walk.get("mode") != "walk":
        return None
    path = walk.get("path")
    if not isinstance(path, list) or len(path) < 2:
        return None
    polygons = metro_map.load_catalog().areas
    poly_id = id(polygons)
    inside = total = 0.0
    for start, end in zip(path, path[1:]):
        if not all(isinstance(pt, (list, tuple)) and len(pt) >= 2 and
                   all(isinstance(v, (int, float)) and isfinite(v) for v in pt[:2])
                   for pt in (start, end)):
            return None
        mid_lat = (start[0] + end[0]) / 2
        length = hypot((end[0] - start[0]) * 111_132,
                       (end[1] - start[1]) * 111_320 * cos(radians(mid_lat)))
        if length <= 0:
            continue
        total += length
        samples = max(1, ceil(length / 20))
        for index in range(samples):
            fraction = (index + 0.5) / samples
            lat = start[0] + (end[0] - start[0]) * fraction
            lng = start[1] + (end[1] - start[1]) * fraction
            key = (poly_id, round(lat, 6), round(lng, 6))
            cached = _AREA_MAP_CACHE.get(key)
            if cached is None:
                cached = metro_map._map_area({"lat": lat, "lng": lng}, polygons)
                if len(_AREA_MAP_CACHE) >= 4096:
                    _AREA_MAP_CACHE.clear()
                _AREA_MAP_CACHE[key] = cached
            matches, _, reason = cached
            if not reason and any(area.code in congested_codes for area in matches):
                inside += length / samples
    return (inside, total) if total > 0 else None


def _walk_congested_ratio(candidate: dict, trip: str, congested_codes: set[str]) -> float | None:
    distances = _walk_congested_distance(candidate, trip, congested_codes)
    return distances[0] / distances[1] if distances else None


def _map_facilities(facilities):
    polygons = metro_map.load_catalog().areas
    poly_id = id(polygons)
    mapped = []
    for facility in facilities:
        checkpoint()
        lat, lng = facility.get("lat"), facility.get("lng")
        if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
            key = (poly_id, round(lat, 6), round(lng, 6))
            cached = _AREA_MAP_CACHE.get(key)
            if cached is None:
                cached = metro_map._map_area(facility, polygons)
                if len(_AREA_MAP_CACHE) >= 4096:
                    _AREA_MAP_CACHE.clear()
                _AREA_MAP_CACHE[key] = cached
            mapped.append(cached)
        else:
            mapped.append(metro_map._map_area(facility, polygons))
    return mapped


async def compare_nearby_crowd(candidates: list[dict], trip: str, lat: float, lng: float,
                               catalog: BusRouteLinkCatalog | None = None, *,
                               now: datetime | None = None,
                               offload_mapping: bool = False) -> dict:
    """Use the entire valid duration set as baseline, even without observations."""
    ids = [candidate.get("candidate_id") for candidate in candidates]
    if any(not isinstance(code, str) or not code.strip() for code in ids) or len(set(ids)) != len(ids):
        return _decision([], None, "invalid_candidate_ids")
    durations = [candidate.get("duration_min") for candidate in candidates]
    fastest = min((d for d in durations if _valid_minutes(d)), default=None)
    rows = []
    for candidate, minutes in zip(candidates, durations, strict=True):
        row = {"candidate_id": candidate["candidate_id"], "duration_min": None, "facility": None,
               "area_code": None, "level": None, "observed_at": None, "reason": None}
        rows.append(row)
        if not _valid_minutes(minutes):
            row["reason"] = "invalid_duration"
            continue
        row["duration_min"] = minutes
        if minutes > fastest + 15 or minutes > fastest * 1.30:
            row["reason"] = "detour_exceeded"
            continue
        checkpoint()
        facility = identify_facility(candidate, trip, lat, lng, catalog)
        row["facility"] = facility
        if facility["status"] != "identified":
            row["reason"] = "facility_unverified"

    eligible = [row for row in rows if row["reason"] is None]
    if len(eligible) < 2:
        return _decision(rows, fastest, "insufficient_candidates")

    areas = {}
    # Reserve the lookup budget for the shortest eligible routes first.
    ordered = sorted(eligible, key=lambda r: r["duration_min"])
    # Workers receive only public facility coordinates, never provider legs.
    facilities = [row["facility"] for row in ordered]
    if offload_mapping:
        points = [{"lat": item["lat"], "lng": item["lng"]} for item in facilities]
        mapped = await asyncio.to_thread(_map_facilities, points)
    else:
        mapped = _map_facilities(facilities)
    checkpoint()
    for row, (matches, distance, reason) in zip(ordered, mapped, strict=True):
        if reason or len(matches) != 1:
            row["reason"] = reason or "ambiguous_mapping"
            continue
        area = matches[0]
        row.update(area_code=area.code, area_name=area.name, area_distance_m=distance)
        if area.code not in areas and len(areas) >= AREA_LIMIT:
            row["reason"] = "area_limit"
            continue
        areas[area.code] = area

    if len(areas) < 2:
        mapped = [row for row in eligible if row["reason"] is None]
        return _decision(rows, fastest, "same_area" if len(mapped) >= 2 else "insufficient_areas")
    if not seoul_crowd.uses_real_crowd():
        return _decision(rows, fastest, "real_provider_unavailable")

    service = seoul_crowd.get_service()
    values = await asyncio.gather(*(service.get_area(area) for area in areas.values()),
                                  return_exceptions=True)
    readings = dict(zip(areas, values, strict=True))
    current = now if now is not None else datetime.now(KST)
    for row in eligible:
        if row["reason"] is not None:
            continue
        code = row["area_code"]
        reading = readings[code]
        if getattr(reading, "area_code", code) != code:
            row["reason"] = "area_mismatch"
            continue
        evidence = metro_map._resolved_area(areas[code], row["area_distance_m"], reading, current)
        row.update(level=evidence["level"], observed_at=evidence["observed_at"],
                   reason=evidence["reason"] or "observed",
                   last_success_used=evidence["last_success_used"],
                   latest_fetch_failed=evidence["latest_fetch_failed"])
    return _rank(rows, fastest)


def _facility_observation(area_codes, areas, readings, distance, now):
    evidence = []
    for code in area_codes:
        reading = readings.get(code)
        if getattr(reading, "area_code", code) != code:
            return None
        item = metro_map._resolved_area(areas[code], distance, reading, now)
        if item["level"] not in LEVELS:
            return None
        evidence.append({**item, "area_code": code})
    result = max(evidence, key=lambda item: LEVELS.index(item["level"]))
    if len(evidence) > 1:
        result = {**result, "area_codes": list(area_codes),
                  "observed_at": min((item["observed_at"] for item in evidence), key=datetime.fromisoformat),
                  "last_success_used": any(item["last_success_used"] for item in evidence),
                  "latest_fetch_failed": any(item["latest_fetch_failed"] for item in evidence)}
    return result


def _has_distinct_observations(rows):
    for index, first in enumerate(rows):
        first_codes = set(first.get("area_codes") or [first["area_code"]])
        for second in rows[index + 1:]:
            if first_codes.isdisjoint(second.get("area_codes") or [second["area_code"]]):
                return True
    return False


def _walk_enrichment_targets(pending, observed, trip):
    """Choose two facilities, then replay exact access endpoints through the walk cache."""
    if not pending:
        return [], []

    def area_codes(item):
        area, evidence = observed[item[2]]
        return set(evidence.get("area_codes") or [area.code])

    first = pending[0]
    primary = [first]
    first_codes = area_codes(first)
    alternatives = [item for item in pending[1:]
                    if item[2] != first[2] and area_codes(item) != first_codes]
    if alternatives:
        primary.append(next((item for item in alternatives if first_codes.isdisjoint(area_codes(item))),
                            alternatives[0]))

    def endpoint_key(item):
        legs = item[0]["legs"]
        first_side = trip == "return"
        leg = legs[0] if first_side else legs[-1]
        path = leg.get("path")
        if leg.get("mode") == "walk" or not isinstance(path, list) or not path:
            return None
        point = path[0] if first_side else path[-1]
        if not isinstance(point, (list, tuple)) or len(point) != 2 or not all(
                isinstance(value, (int, float)) and isfinite(value) for value in point):
            return None
        return item[2], tuple(point)

    primary_ids = {item[0]["candidate_id"] for item in primary}
    endpoints = {key for item in primary if (key := endpoint_key(item)) is not None}
    reuse = [item for item in pending if item[0]["candidate_id"] not in primary_ids
             and endpoint_key(item) in endpoints]
    return primary, reuse


async def compare_facility_first(candidates: list[dict], trip: str, lat: float, lng: float,
                                 catalog: BusRouteLinkCatalog | None = None, *,
                                 now: datetime | None = None,
                                 departure_at: datetime | None = None,
                                 offload_mapping: bool = False,
                                 other_endpoint: tuple[float, float] | None = None,
                                 diagnostics: dict | None = None,
                                 walk_enricher: Callable[[list[dict]], Awaitable[None]] | None = None,
                                 extra_routes: Callable[[dict, dict, float | None], Awaitable[list[dict]]] | None = None) -> dict:
    """Observe festival-side stops first; recommend only complete provider routes.

    Supplementary routes, when supplied, must be real provider responses with
    verified festival walking geometry and the same official facility identity.
    """
    started = perf_counter()
    timing_ms = {}
    progress = diagnostics if diagnostics is not None else {}
    progress.update(stage="validation", candidate_count=len(candidates), timing_ms=timing_ms,
                    facility_count=0, mapped_count=0, observed_count=0, evaluations=[])
    def finish(result):
        for row in result.get("evaluations", []):
            row.pop("unmapped_candidate", None)
        result["timing_ms"] = {**timing_ms, "total": round((perf_counter() - started) * 1000, 1)}
        progress["stage"] = "complete"
        order = {candidate["candidate_id"]: i for i, candidate in enumerate(candidates, 1)}
        scopes = progress.get("historical_scopes", [])
        if scopes:
            result["historical_scopes"] = scopes
            labels = {
                "historical_sdot_facility_point": "과거 시설 인근 보행 인파",
                "historical_subway_onboard": "과거 지하철 차내 혼잡",
            }
            result["historical_notice"] = " ".join(
                f"{labels[item['scope']]}를 비교한 후보 중 {order[item['candidate_id']]}번 경로의 노출이 낮아요."
                for item in scopes if item["candidate_id"] in order
            )
        elif progress.get("auxiliary_status") in (
            "auxiliary_busy", "auxiliary_budget_unavailable", "auxiliary_timeout", "auxiliary_unavailable",
        ) and any(row.get("level") in LEVELS for row in result.get("evaluations", [])):
            result["historical_notice"] = "과거 통계는 확인하지 못했어요. 실시간 관측은 확인된 승하차 시설 주변 구역에 한정돼요."
        if result.get("selection_basis") in ("historical_sdot_facility_point", "historical_subway_onboard"):
            result["evidence_kind"] = "historical_estimate"
            live_rows = [row for row in result.get("evaluations", []) if row.get("level") in LEVELS]
            if live_rows:
                levels = ", ".join(
                    f"{order[row['candidate_id']]}번 {row['level']}" for row in live_rows
                    if row["candidate_id"] in order
                )
                if levels:
                    result["historical_notice"] = (
                        f"실시간 지역 인파 관측은 {levels}입니다. " + result.get("historical_notice", "")
                    ).strip()
        elif result.get("recommended_candidate_id"):
            result["evidence_kind"] = "live_area"
        else:
            result["evidence_kind"] = "partial" if scopes or any(
                row.get("level") for row in result.get("evaluations", [])) else "unavailable"
        area_levels = progress.get("observed_area_levels") or {}
        if len(area_levels) >= 2:
            congested_areas = sum(1 for lvl in area_levels.values() if lvl in CONGESTED_LEVELS)
            ratio = congested_areas / len(area_levels)
            result["observed_area_count"] = len(area_levels)
            result["congested_area_ratio"] = round(ratio, 3)
            if ratio >= 0.70:
                result["mostly_congested"] = True
        result["diagnostics"] = {
            "walk_targets": progress.get("walk_targets", []),
            "walk_api_calls": progress.get("walk_api_calls", 0),
            "transit_api_calls": progress.get("transit_api_calls", 0),
            "supplement_attempts": progress.get("supplement_attempts", []),
            "facility_count": progress.get("facility_count", 0),
            "mapped_count": progress.get("mapped_count", 0),
            "observed_count": progress.get("observed_count", 0),
            "auxiliary_status": progress.get("auxiliary_status"),
        }
        return result
    ids = [candidate.get("candidate_id") for candidate in candidates]
    if any(not isinstance(code, str) or not code.strip() for code in ids) or len(set(ids)) != len(ids):
        return finish(_decision([], None, "invalid_candidate_ids"))
    progress["stage"] = "discovery"
    try:
        discovered = (await asyncio.to_thread(nearby_facilities, lat, lng, catalog)
                      if offload_mapping else nearby_facilities(lat, lng, catalog))
    finally:
        timing_ms["discovery"] = round((perf_counter() - started) * 1000, 1)
    if discovered.get("status") == "facility_unverified":
        return finish(_decision([], None, discovered["reason"]))
    facilities = ([{**item, "mode": "subway"} for item in discovered["subway"]]
                  + [{**item, "mode": "bus"} for item in discovered["bus"]])
    ranked_candidates = sorted(
        (candidate for candidate in candidates if _valid_minutes(candidate.get("duration_min"))),
        key=lambda candidate: candidate["duration_min"],
    )
    fastest = ranked_candidates[0]["duration_min"] if ranked_candidates else None
    identities = {}
    facility_priority = {}
    for candidate in ranked_candidates:
        minutes = candidate["duration_min"]
        if minutes > fastest + 15 or minutes > fastest * 1.30:
            continue
        facility = identify_facility(candidate, trip, lat, lng, catalog)
        identities[candidate["candidate_id"]] = facility
        if facility.get("status") == "identified":
            key = facility["mode"], facility["facility_id"]
            facility_priority.setdefault(key, len(facility_priority))
    facilities.sort(key=lambda facility: facility_priority.get(
        (facility["mode"], facility["facility_id"]), len(facility_priority)))
    progress["facility_count"] = len(facilities)
    if not facilities:
        return finish(_decision([], None, "no_nearby_facilities"))
    progress["stage"] = "mapping"
    points = [{"lat": item["lat"], "lng": item["lng"]} for item in facilities]
    try:
        if offload_mapping:
            mapped = await asyncio.to_thread(_map_facilities, points)
        else:
            mapped = _map_facilities(points)
    finally:
        timing_ms["mapping"] = round((perf_counter() - started) * 1000 - timing_ms["discovery"], 1)
    areas = {}
    selected = {}
    unmapped_reasons: dict[tuple[str, str], str] = {}
    observation_codes = {}
    for facility, (matches, distance, reason) in zip(facilities, mapped, strict=True):
        checkpoint()
        fkey = (facility["mode"], facility["facility_id"])
        overlap_codes = ()
        if reason == "competing_areas" and distance == 0 and len(matches) == 2:
            overlap_codes = _nested_overlap_codes(facility["lat"], facility["lng"], metro_map.load_catalog())
            if set(overlap_codes) != {area.code for area in matches}:
                overlap_codes = ()
        if not overlap_codes and (reason or len(matches) != 1):
            # Distinguish outside official observation area vs ambiguous/mapping error.
            unmapped_reasons[fkey] = (
                "outside_observed_area"
                if (len(matches) == 0 and reason in (None, "outside_area", "no_area_match", "unmapped"))
                else "mapping_error"
            )
            continue
        area = matches[0]
        codes = overlap_codes or (area.code,)
        if len(areas.keys() | set(codes)) > AREA_LIMIT:
            continue
        areas.update((match.code, match) for match in matches)
        observation_codes[fkey] = codes
        selected[fkey] = (facility, area, distance)
    progress["mapped_count"] = len(selected)
    progress["stage"] = "citydata"
    current = now if now is not None else datetime.now(KST)
    readings = {}
    progress["area_count"] = 0

    async def observe(codes):
        if codes and seoul_crowd.uses_real_crowd():
            progress["area_count"] += len(codes)
            service = seoul_crowd.get_service()
            values = await asyncio.gather(*(service.get_area(areas[code]) for code in codes),
                                          return_exceptions=True)
            readings.update(zip(codes, values, strict=True))

    try:
        existing_codes = list(dict.fromkeys(
            code for key in selected if key in facility_priority for code in observation_codes[key]
        ))
        await observe(existing_codes)
        quiet_fastest = False
        for candidate in ranked_candidates:
            if candidate["duration_min"] != fastest:
                break
            facility = identities[candidate["candidate_id"]]
            if facility.get("status") != "identified":
                continue
            key = (facility["mode"], facility["facility_id"])
            entry = selected.get(key)
            if entry is None:
                continue
            _, _, distance = entry
            evidence = _facility_observation(observation_codes[key], areas, readings, distance, current)
            if (evidence is not None and evidence["level"] == "여유"
                    and has_verified_festival_walk(candidate, trip, lat, lng, facility, other_endpoint)):
                quiet_fastest = True
                break
        if not quiet_fastest:
            await observe([code for code in areas if code not in readings])
    finally:
        timing_ms["citydata"] = round((perf_counter() - started) * 1000
                                      - timing_ms["discovery"] - timing_ms["mapping"], 1)
    progress["citydata_error_count"] = sum(isinstance(value, Exception) for value in readings.values())
    observed = {}
    for key, (_, _, distance) in selected.items():
        evidence = _facility_observation(observation_codes[key], areas, readings, distance, current)
        if evidence is not None:
            observed[key] = (areas[evidence["area_code"]], evidence)
    progress["observed_count"] = len(observed)
    progress["observed_area_levels"] = {
        area.code: evidence["level"] for area, evidence in observed.values()
    }
    progress["stage"] = "connection"
    rows = []
    progress["evaluations"] = rows
    pending = []
    for candidate in candidates:
        checkpoint()
        minutes = candidate.get("duration_min")
        row = {"candidate_id": candidate["candidate_id"], "duration_min": minutes,
               "facility": None, "area_code": None, "level": None,
               "observed_at": None, "reason": None}
        rows.append(row)
        if not _valid_minutes(minutes):
            row["reason"] = "invalid_duration"
            continue
        if minutes > fastest + 15 or minutes > fastest * 1.30:
            row["reason"] = "detour_exceeded"
            continue
        facility = identities[candidate["candidate_id"]]
        row["facility"] = facility
        if facility.get("status") != "identified":
            row["reason"] = "facility_unverified"
            row["facility_diagnostic"] = facility.get("diagnostic")
            continue
        key = facility["mode"], facility["facility_id"]
        if key not in selected or key not in observed:
            if unmapped_reasons.get(key) == "outside_observed_area":
                row["reason"] = "outside_observed_area"
                row["unmapped_candidate"] = candidate
            elif unmapped_reasons.get(key) == "mapping_error":
                row["reason"] = "mapping_error"
            else:
                row["reason"] = "unobserved_facility"
            if row["reason"] != "mapping_error":
                row["unmapped_candidate"] = candidate
            continue
        pending.append((candidate, row, key))
    pending.sort(key=lambda item: (LEVELS.index(observed[item[2]][1]["level"]),
                                   item[1]["duration_min"]))
    # Use complete base routes before spending any of the walk request budget.
    verified_keys = {
        key for candidate, row, key in pending
        if has_verified_festival_walk(candidate, trip, lat, lng, row["facility"], other_endpoint)
    }
    verified_rows = [observed[key][1] for key in verified_keys]
    enough_base_routes = len(verified_keys) >= 2 and _has_distinct_observations(verified_rows)
    best_verified = min((LEVELS.index(row["level"]) for row in verified_rows), default=len(LEVELS))
    need_walk = not enough_base_routes or any(
        key not in verified_keys and LEVELS.index(observed[key][1]["level"]) < best_verified
        for _, _, key in pending
    )
    walk_pending = [item for item in pending if item[2] not in verified_keys] if need_walk else []
    walk_priority, walk_reuse = _walk_enrichment_targets(walk_pending, observed, trip)
    progress["walk_targets"] = [
        {"candidate_id": item[0]["candidate_id"], "mode": item[2][0],
         "facility_id": item[2][1], "area_code": observed[item[2]][0].code}
        for item in walk_priority]
    if walk_enricher is not None and walk_priority:
        progress["stage"] = "walk"
        walk_started = perf_counter()
        try:
            await walk_enricher([item[0] for item in (*walk_priority, *walk_reuse)])
        finally:
            timing_ms["walk"] = round((perf_counter() - walk_started) * 1000, 1)
        progress["stage"] = "connection"
    for candidate, row, key in pending:
        checkpoint()
        facility = row["facility"]
        row["walk_diagnostic"] = candidate.get("access_walk_diagnostics")
        connection_failure = festival_walk_failure(candidate, trip, lat, lng, facility, other_endpoint)
        if connection_failure is not None:
            row["reason"] = "festival_walk_unverified"
            row["connection_failure"] = connection_failure
            continue
        area, evidence = observed[key]
        row.update(area_code=area.code, area_name=area.name,
                   level=evidence["level"], observed_at=evidence["observed_at"],
                   reason="observed", last_success_used=evidence["last_success_used"],
                   latest_fetch_failed=evidence["latest_fetch_failed"],
                   festival_walk_verified=True)
        if "area_codes" in evidence:
            row["area_codes"] = evidence["area_codes"]
    unobserved_pending = [row for row in rows if row.get("unmapped_candidate") is not None]
    if need_walk and walk_enricher is not None and unobserved_pending and len(walk_priority) < 2:
        await walk_enricher([row["unmapped_candidate"] for row in unobserved_pending[:2 - len(walk_priority)]])
    for row in unobserved_pending:
        candidate = row["unmapped_candidate"]
        row["festival_walk_verified"] = has_verified_festival_walk(
            candidate, trip, lat, lng, row["facility"], other_endpoint)
        if not row["festival_walk_verified"]:
            row["reason"] = "festival_walk_unverified"
    connected = [row for row in rows if row["level"] is not None]
    connected_levels = {r["level"] for r in connected}
    best_connected_idx = min((LEVELS.index(lvl) for lvl in connected_levels), default=len(LEVELS))
    has_quieter_observed = any(
        LEVELS.index(ev["level"]) < best_connected_idx and k not in {(r["facility"]["mode"], r["facility"]["facility_id"]) for r in connected}
        for k, (_, ev) in observed.items()
    )
    need_supplement = (
        len({(r["facility"]["mode"], r["facility"]["facility_id"]) for r in connected}) < 2
        or not _has_distinct_observations(connected)
        or (len(connected_levels) == 1 and best_connected_idx > 0 and has_quieter_observed)
    )
    fastest_is_quiet = any(row["duration_min"] == fastest and row["level"] == "여유"
                           for row in connected)
    if extra_routes is not None and need_supplement and not fastest_is_quiet:
        progress["stage"] = "supplement"
        supplement_started = perf_counter()
        try:
            additions = await extra_routes(selected, observed, fastest)
        finally:
            timing_ms["supplement"] = round((perf_counter() - supplement_started) * 1000, 1)
        progress["supplement_count"] = len(additions)
        for candidate in additions:
            checkpoint()
            minutes = candidate.get("duration_min")
            row = {"candidate_id": candidate.get("candidate_id"), "duration_min": minutes,
                   "facility": None, "area_code": None, "level": None,
                   "observed_at": None, "reason": None}
            rows.append(row)
            if (not isinstance(row["candidate_id"], str)
                    or row["candidate_id"] in {r["candidate_id"] for r in rows[:-1]}
                    or not _valid_minutes(minutes)):
                row["reason"] = "invalid_supplementary_candidate"
                continue
            if minutes > fastest + 15 or minutes > fastest * 1.30:
                row["reason"] = "detour_exceeded"
                continue
            facility = identify_facility(candidate, trip, lat, lng, catalog)
            row["facility"] = facility
            key = (facility.get("mode"), facility.get("facility_id"))
            if key not in observed or key not in selected:
                row["reason"] = "unobserved_facility"
                continue
            if not has_verified_festival_walk(candidate, trip, lat, lng, facility, other_endpoint):
                row["reason"] = "festival_walk_unverified"
                continue
            area, evidence = observed[key]
            row.update(area_code=area.code, area_name=area.name,
                       level=evidence["level"], observed_at=evidence["observed_at"],
                       reason="observed", last_success_used=evidence["last_success_used"],
                       latest_fetch_failed=evidence["latest_fetch_failed"],
                       festival_walk_verified=True)
            if "area_codes" in evidence:
                row["area_codes"] = evidence["area_codes"]
            candidates.append(candidate)
        progress["stage"] = "connection"
    timing_ms["connection"] = round((perf_counter() - started) * 1000
                                    - sum(timing_ms.values()), 1)
    connected = [row for row in rows if row["level"] is not None]
    auxiliary = {"status": "unobserved", "reason": "departure_unverified"}
    if departure_at is not None and sum(row.get("festival_walk_verified") is True for row in rows) >= 2:
        progress["stage"] = "auxiliary"
        auxiliary_started = perf_counter()
        auxiliary = await _bounded_auxiliary(candidates, rows, departure_at)
        timing_ms["auxiliary"] = round((perf_counter() - auxiliary_started) * 1000, 1)
        progress["auxiliary_status"] = auxiliary.get("reason", auxiliary["status"])
    if auxiliary.get("status") == "evaluated":
        progress["historical_scopes"] = [
            {"scope": scope, "candidate_id": auxiliary[key]["candidate_id"]}
            for key, scope in (("sdot", "historical_sdot_facility_point"),
                               ("subway", "historical_subway_onboard"))
            if auxiliary[key].get("candidate_id") in auxiliary[key].get("compared_ids", [])
        ]
    auxiliary_choice = _auxiliary_decision(rows, fastest, auxiliary)
    progress["stage"] = "selection"
    candidate_by_id = {candidate["candidate_id"]: candidate for candidate in candidates}
    distinct_facilities = {(row["facility"]["mode"], row["facility"]["facility_id"]) for row in connected}

    # 1. Official relative comparison (>= 2 facilities & >= 2 distinct areas)
    if len(distinct_facilities) >= 2 and _has_distinct_observations(connected):
        best = min(connected, key=lambda row: (LEVELS.index(row["level"]), row["duration_min"]))
        same_level = all(row["level"] == best["level"] for row in connected)
        if not same_level:
            result = _decision(rows, fastest, "lowest_level_then_duration", best)
            result["selection_basis"] = "lower_crowd_level"
            return finish(result)
        if best["level"] in CONGESTED_LEVELS:
            # All connected official routes are congested; try crowd-zone avoidance before withholding.
            avoided = _try_crowd_zone_avoidance(rows, connected, observed, trip, lat, lng, other_endpoint, fastest, candidate_by_id)
            if avoided is not None:
                return finish(avoided)
            if auxiliary_choice is not None:
                return finish(auxiliary_choice)
            return finish(_decision(rows, fastest, "all_congested" if all(
                row.get("level") in CONGESTED_LEVELS for row in rows if row.get("reason") not in
                ("detour_exceeded", "invalid_duration", "facility_unverified", "festival_walk_unverified"))
                else "insufficient_evidence"))
        if all(row["duration_min"] == best["duration_min"] for row in connected):
            return finish(_decision(rows, fastest, "same_level_same_duration", best, tied=True))
        result = _decision(rows, fastest, "same_level_shorter_route", best)
        result["crowd_advantage"] = False
        result["selection_basis"] = "duration_tiebreak"
        return finish(result)

    # 2. Solo official '여유' facility (no need for 2 facilities/areas when officially quiet)
    quiet_connected = [row for row in connected if row["level"] == "여유"]
    if quiet_connected:
        best = min(quiet_connected, key=lambda row: row["duration_min"])
        result = _decision(rows, fastest, "solo_quiet_official", best)
        result["crowd_advantage"] = True
        result["selection_basis"] = "solo_quiet_official"
        return finish(result)

    # 3. Official crowd-zone avoidance for verified unmapped (outside_observed_area) candidates
    avoided = _try_crowd_zone_avoidance(rows, connected, observed, trip, lat, lng, other_endpoint, fastest, candidate_by_id)
    if avoided is not None:
        return finish(avoided)

    if auxiliary_choice is not None:
        return finish(auxiliary_choice)

    # 4. Withhold when evidence is insufficient or all connected are congested
    if len(connected) < 2:
        return finish(_decision(rows, fastest, "insufficient_connected_facilities"))
    if all(row["level"] in CONGESTED_LEVELS for row in connected) and all(
        row.get("level") in CONGESTED_LEVELS for row in rows if row.get("reason") not in
        ("detour_exceeded", "invalid_duration", "facility_unverified", "festival_walk_unverified")):
        return finish(_decision(rows, fastest, "all_congested"))
    if len(distinct_facilities) < 2:
        return finish(_decision(rows, fastest, "insufficient_observed_facilities"))
    return finish(_decision(rows, fastest, "same_area"))


def _try_crowd_zone_avoidance(rows, connected, observed, trip, lat, lng, other_endpoint, fastest, candidate_by_id=None):
    """Recommend a verified outside-area candidate whose walk leg avoids congested official polygons."""
    congested_codes = {
        area.code for _, (area, ev) in observed.items()
        if ev.get("level") in CONGESTED_LEVELS
    }
    if not congested_codes:
        return None
    congested_connected = [r for r in connected if r["level"] in CONGESTED_LEVELS]
    if not congested_connected:
        return None
    baseline = min(congested_connected, key=lambda row: row["duration_min"])
    baseline_route = (candidate_by_id or {}).get(baseline["candidate_id"])
    baseline_distances = _walk_congested_distance(baseline_route, trip, congested_codes) if baseline_route else None
    if baseline_distances is None or baseline_distances[0] <= 0:
        return None
    baseline_ratio = baseline_distances[0] / baseline_distances[1]
    avoid_candidates = []
    for row in rows:
        cand = row.pop("unmapped_candidate", None)
        if cand is None or row.get("reason") != "outside_observed_area":
            continue
        facility = row.get("facility")
        if not facility or not has_verified_festival_walk(cand, trip, lat, lng, facility, other_endpoint):
            continue
        distances = _walk_congested_distance(cand, trip, congested_codes)
        ratio = distances[0] / distances[1] if distances else None
        if ratio is not None and ratio < baseline_ratio and distances[0] < baseline_distances[0]:
            row["congested_polygon_ratio"] = round(ratio, 3)
            row["baseline_congested_polygon_ratio"] = round(baseline_ratio, 3)
            row["congested_polygon_distance_m"] = round(distances[0], 1)
            row["baseline_congested_polygon_distance_m"] = round(baseline_distances[0], 1)
            avoid_candidates.append((ratio, row["duration_min"], row))
    if not avoid_candidates:
        return None
    avoid_candidates.sort(key=lambda item: (item[0], item[1]))
    best_ratio, _, best_row = avoid_candidates[0]
    best_row["reason"] = "crowd_zone_avoidance"
    result = _decision(rows, fastest, "crowd_zone_avoidance", best_row)
    result["crowd_advantage"] = True
    result["selection_basis"] = "crowd_zone_avoidance"
    result["avoidance_ratio"] = round(1.0 - best_ratio / baseline_ratio, 3)
    return result
