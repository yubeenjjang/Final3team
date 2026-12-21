"""Compare CityData around verified festival-side stops, independently of v2."""

import asyncio
from datetime import datetime
from math import isfinite
from time import perf_counter
from collections.abc import Awaitable, Callable

from api.providers.route_base import KST
from api.services import metro_map, seoul_crowd
from api.services.bus_route_link_map import BusRouteLinkCatalog
from api.services.route_nearby_facility import identify_facility, nearby_facilities, has_verified_festival_walk
from api.services.route_decision_budget import checkpoint

AREA_LIMIT = 8
LEVELS = ("여유", "보통", "약간 붐빔", "붐빔")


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


def _map_facilities(facilities):
    polygons = metro_map.load_catalog().areas
    mapped = []
    for facility in facilities:
        checkpoint()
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


async def compare_facility_first(candidates: list[dict], trip: str, lat: float, lng: float,
                                 catalog: BusRouteLinkCatalog | None = None, *,
                                 now: datetime | None = None,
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
        result["timing_ms"] = {**timing_ms, "total": round((perf_counter() - started) * 1000, 1)}
        progress["stage"] = "complete"
        result["diagnostics"] = {
            "walk_targets": progress.get("walk_targets", []),
            "walk_api_calls": progress.get("walk_api_calls", 0),
            "transit_api_calls": progress.get("transit_api_calls", 0),
            "supplement_attempts": progress.get("supplement_attempts", []),
            "facility_count": progress.get("facility_count", 0),
            "mapped_count": progress.get("mapped_count", 0),
            "observed_count": progress.get("observed_count", 0),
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
    progress["mapped_count"] = sum(1 for matches, _, reason in mapped if len(matches) == 1 and not reason)
    areas = {}
    selected = {}
    for facility, (matches, distance, reason) in zip(facilities, mapped, strict=True):
        checkpoint()
        if reason or len(matches) != 1:
            continue
        area = matches[0]
        if area.code not in areas and len(areas) >= AREA_LIMIT:
            continue
        areas[area.code] = area
        selected[(facility["mode"], facility["facility_id"])] = (facility, area, distance)
    if len(areas) < 2:
        return finish(_decision([], None, "insufficient_areas"))
    if not seoul_crowd.uses_real_crowd():
        return finish(_decision([], None, "real_provider_unavailable"))
    progress["stage"] = "citydata"
    progress["area_count"] = len(areas)
    try:
        values = await asyncio.gather(*(seoul_crowd.get_service().get_area(area)
                                        for area in areas.values()), return_exceptions=True)
    finally:
        timing_ms["citydata"] = round((perf_counter() - started) * 1000
                                      - timing_ms["discovery"] - timing_ms["mapping"], 1)
    readings = dict(zip(areas, values, strict=True))
    progress["citydata_error_count"] = sum(isinstance(value, Exception) for value in values)
    current = now if now is not None else datetime.now(KST)
    observed = {}
    for key, (_, area, distance) in selected.items():
        reading = readings[area.code]
        if isinstance(reading, Exception) or getattr(reading, "area_code", area.code) != area.code:
            continue
        evidence = metro_map._resolved_area(area, distance, reading, current)
        if evidence["level"] in LEVELS:
            observed[key] = (area, evidence)
    progress["observed_count"] = len(observed)
    progress["stage"] = "connection"
    fastest = min((candidate["duration_min"] for candidate in candidates
                   if _valid_minutes(candidate.get("duration_min"))), default=None)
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
        facility = identify_facility(candidate, trip, lat, lng, catalog)
        row["facility"] = facility
        if facility.get("status") != "identified":
            row["reason"] = "facility_unverified"
            row["facility_diagnostic"] = facility.get("diagnostic")
            continue
        key = facility["mode"], facility["facility_id"]
        if key not in selected or key not in observed:
            row["reason"] = "unobserved_facility"
            continue
        pending.append((candidate, row, key))
    pending.sort(key=lambda item: (LEVELS.index(observed[item[2]][1]["level"]),
                                   item[1]["duration_min"]))
    # Spend scarce walk lookups on different official facilities and areas.
    walk_priority = []
    seen_facilities = set()
    seen_areas = set()
    for item in pending:
        key = item[2]
        area_code = observed[key][0].code
        if key in seen_facilities or area_code in seen_areas:
            continue
        walk_priority.append(item)
        seen_facilities.add(key)
        seen_areas.add(area_code)
        if len(walk_priority) == 2:
            break
    progress["walk_targets"] = [
        {"candidate_id": item[0]["candidate_id"], "mode": item[2][0],
         "facility_id": item[2][1], "area_code": observed[item[2]][0].code}
        for item in walk_priority]
    if walk_enricher is not None and walk_priority:
        progress["stage"] = "walk"
        walk_started = perf_counter()
        try:
            await walk_enricher([item[0] for item in walk_priority])
        finally:
            timing_ms["walk"] = round((perf_counter() - walk_started) * 1000, 1)
        progress["stage"] = "connection"
    for candidate, row, key in pending:
        checkpoint()
        facility = row["facility"]
        row["walk_diagnostic"] = candidate.get("access_walk_diagnostics")
        if not has_verified_festival_walk(candidate, trip, lat, lng, facility, other_endpoint):
            row["reason"] = "festival_walk_unverified"
            continue
        area, evidence = observed[key]
        row.update(area_code=area.code, area_name=area.name,
                   level=evidence["level"], observed_at=evidence["observed_at"],
                   reason="observed", last_success_used=evidence["last_success_used"],
                   latest_fetch_failed=evidence["latest_fetch_failed"])
    connected = [row for row in rows if row["level"] is not None]
    if (extra_routes is not None and
            (len({(r["facility"]["mode"], r["facility"]["facility_id"]) for r in connected}) < 2
             or len({r["area_code"] for r in connected}) < 2)):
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
                       latest_fetch_failed=evidence["latest_fetch_failed"])
            candidates.append(candidate)
        progress["stage"] = "connection"
    timing_ms["connection"] = round((perf_counter() - started) * 1000
                                    - sum(timing_ms.values()), 1)
    if len([row for row in rows if row["level"] is not None]) < 2:
        return finish(_decision(rows, fastest, "insufficient_connected_facilities"))
    connected = [row for row in rows if row["level"] is not None]
    if len({(row["facility"]["mode"], row["facility"]["facility_id"]) for row in connected}) < 2:
        return finish(_decision(rows, fastest, "insufficient_observed_facilities"))
    if len({row["area_code"] for row in connected}) < 2:
        return finish(_decision(rows, fastest, "same_area"))
    best = min(connected, key=lambda row: (LEVELS.index(row["level"]), row["duration_min"]))
    same_level = all(row["level"] == best["level"] for row in connected)
    if same_level and all(row["duration_min"] == best["duration_min"] for row in connected):
        return finish(_decision(rows, fastest, "same_level_same_duration", best, tied=True))
    if same_level:
        result = _decision(rows, fastest, "same_level_shorter_route", best)
        result["crowd_advantage"] = False
        result["selection_basis"] = "duration_tiebreak"
        return finish(result)
    result = _decision(rows, fastest, "lowest_level_then_duration", best)
    result["selection_basis"] = "lower_crowd_level"
    return finish(result)
