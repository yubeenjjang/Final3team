"""STEP 05 walking population evidence for normalized TMAP/Kakao candidates.

This module does not alter route ranking or the public route response. Distances
refer only to supplied walk geometry; missing access walks are never inferred.
"""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any
from api.services.route_decision_budget import checkpoint

from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog, classify_areas, load_catalog, point_distance_m

LEVEL_POINTS = {"여유": 0.0, "보통": 33.33, "약간 붐빔": 66.67, "붐빔": 100.0}
STALE_AFTER = timedelta(minutes=45)
SOURCE = "seoul_citydata"
LOSS_REASONS = ("boundary", "overlap", "outside_observation_areas", "area_not_selected",
                "observation_failed", "stale_observation", "invalid_observation")


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return None
    return float(value)


def _point(value: object) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    lat, lng = map(_number, value)
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def _crossings(a: tuple[float, float], b: tuple[float, float], areas: Sequence[SeoulArea]) -> list[float]:
    """Split a route segment at every polygon outer/hole edge (planar lat/lng)."""
    ax, ay, bx, by = a[1], a[0], b[1], b[0]
    dx, dy = bx - ax, by - ay
    values = [0.0, 1.0]
    for area in areas:
        checkpoint()
        for polygon in area.polygons:
            for ring in polygon:
                for p, q in zip(ring, ring[1:]):
                    checkpoint()
                    px, py, qx, qy = p[1], p[0], q[1], q[0]
                    ex, ey = qx - px, qy - py
                    det = dx * ey - dy * ex
                    if abs(det) < 1e-18:
                        continue
                    rx, ry = px - ax, py - ay
                    t = (rx * ey - ry * ex) / det
                    u = (rx * dy - ry * dx) / det
                    if 0 < t < 1 and 0 <= u <= 1:
                        values.append(t)
    return sorted(set(round(value, 12) for value in values))


def map_walk_leg(leg: Mapping[str, Any], catalog: SeoulAreaCatalog) -> dict[str, Any]:
    """Partition one supplied walk leg; ambiguous overlap and boundary stay unobserved."""
    duration = _number(leg.get("duration_min"))
    raw_path = leg.get("path")
    path = [_point(item) for item in raw_path] if isinstance(raw_path, list) else []
    if duration is None or duration <= 0 or len(path) < 2 or any(point is None for point in path):
        return {"status": "unknown", "reason": "missing_walk_geometry_or_duration", "distance_m": None,
                "duration_min": duration, "area_distance_m": {}, "unmapped_distance_m": None,
                "unmapped_by_reason_m": None}
    distances: dict[str, float] = defaultdict(float)
    unmapped: dict[str, float] = defaultdict(float)
    overlap_pairs: dict[tuple[str, ...], float] = defaultdict(float)
    total = 0.0
    for a, b in zip(path, path[1:]):
        checkpoint()
        length = point_distance_m(*a, *b)
        total += length
        if length <= 0:
            continue
        areas = catalog.candidates_for(a, b)
        for left, right in zip((cuts := _crossings(a, b, areas)), cuts[1:]):
            checkpoint()
            mid = (left + right) / 2
            center = (a[0] + (b[0] - a[0]) * mid, a[1] + (b[1] - a[1]) * mid)
            classification = classify_areas(*center, areas, boundary_margin_m=0)
            matched = classification.auto_areas
            if len(matched) == 1:
                distances[matched[0].code] += length * (right - left)
            else:
                reason = ("overlap" if len(matched) > 1 else "boundary" if classification.near_boundary
                          else "outside_observation_areas")
                portion = length * (right - left)
                unmapped[reason] += portion
                if reason == "overlap":
                    overlap_pairs[tuple(sorted(area.code for area in matched))] += portion
    if total <= 0:
        return {"status": "unknown", "reason": "zero_length_geometry", "distance_m": 0.0,
                "duration_min": duration, "area_distance_m": {}, "unmapped_distance_m": 0.0,
                "unmapped_by_reason_m": {}}
    mapped = min(total, sum(distances.values()))
    balance_error = abs(total - sum(distances.values()) - sum(unmapped.values()))
    no_match_reason = ("outside_observation_areas" if set(unmapped) == {"outside_observation_areas"}
                       else "boundary_or_overlap")
    return {"status": "available" if mapped else "unknown", "reason": None if mapped else no_match_reason,
            "distance_m": total, "duration_min": duration, "area_distance_m": dict(distances),
            "unmapped_distance_m": max(0.0, total - mapped),
            "unmapped_by_reason_m": dict(unmapped), "mapping_balance_error_m": balance_error,
            "overlap_area_pairs_m": {"|".join(codes): round(distance, 2)
                                     for codes, distance in sorted(overlap_pairs.items())}}


def _reading(reading: Any, now: datetime) -> tuple[str, str | None, str | None, float | None]:
    status = getattr(reading, "status", None)
    data = getattr(reading, "data", None)
    level = getattr(data, "congest_level", None)
    observed = getattr(data, "observed_at", None)
    if status not in ("ok", "available", "stale"):
        return "unknown", None, None, None
    if not isinstance(observed, datetime) or observed.tzinfo is None:
        return "unknown", None, None, None
    stamp = observed.isoformat()
    age = now - observed.astimezone(now.tzinfo)
    if status == "stale" or age > STALE_AFTER or age < timedelta(0):
        return "stale", level, stamp, None
    points = LEVEL_POINTS.get(level)
    return ("available", level, stamp, points) if points is not None else ("unknown", level, stamp, None)


async def evaluate_walk_population(
    candidates: Sequence[Mapping[str, Any]],
    get_area: Callable[[SeoulArea], Awaitable[Any]],
    *,
    provider: str,
    catalog: SeoulAreaCatalog | None = None,
    now: datetime | None = None,
    selected_area_codes: set[str] | None = None,
    planned_walks: Sequence[list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Return private STEP 05 evidence, fetching each area at most once per call.

    Pass ``seoul_crowd.get_service().get_area`` in production to reuse its 60s
    cache. The caller owns request failure isolation; individual fetch failures
    are contained here and do not raise into the route response.
    """
    catalog = catalog or load_catalog()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    planned = []
    needed: dict[str, SeoulArea] = {}
    for index, candidate in enumerate(candidates):
        legs = candidate.get("legs")
        legs = legs if isinstance(legs, list) else []
        walks = planned_walks[index] if planned_walks is not None else [
            map_walk_leg(leg, catalog) for leg in legs if isinstance(leg, Mapping) and leg.get("mode") == "walk"
        ]
        missing_first = provider == "kakao" and bool(legs) and legs[0].get("mode") != "walk"
        missing_last = provider == "kakao" and bool(legs) and legs[-1].get("mode") != "walk"
        planned.append((candidate.get("candidate_id"), walks, missing_first, missing_last))
        for walk in walks:
            for code in walk["area_distance_m"]:
                area = catalog.get(code)
                if area is not None:
                    needed[code] = area

    fetch_failed = object()

    async def fetch(code: str, area: SeoulArea) -> tuple[str, Any]:
        try:
            return code, await get_area(area)
        except Exception:
            return code, fetch_failed

    readings = dict(await asyncio.gather(*(fetch(code, area) for code, area in needed.items()
                                           if selected_area_codes is None or code in selected_area_codes)))
    results = []
    for candidate_id, walks, missing_first, missing_last in planned:
        whole_distance = sum(w["distance_m"] or 0 for w in walks)
        whole_time = sum(w["duration_min"] or 0 for w in walks)
        observed_distance = observed_time = weighted_points = 0.0
        losses: dict[str, float] = defaultdict(float)
        loss_times: dict[str, float] = defaultdict(float)
        area_evidence: dict[str, dict[str, Any]] = {}
        for walk in walks:
            length = walk["distance_m"]
            if not length:
                continue
            for reason, distance in (walk["unmapped_by_reason_m"] or {}).items():
                losses[reason] += distance
                loss_times[reason] += walk["duration_min"] * distance / length
            for code, distance in walk["area_distance_m"].items():
                if selected_area_codes is not None and code not in selected_area_codes:
                    loss_reason = "area_not_selected"
                    status, level, stamp, points = "unknown", None, None, None
                elif readings.get(code) is fetch_failed:
                    loss_reason = "observation_failed"
                    status, level, stamp, points = "unknown", None, None, None
                else:
                    status, level, stamp, points = _reading(readings.get(code), now)
                    loss_reason = "stale_observation" if status == "stale" else "invalid_observation"
                duration = walk["duration_min"] * distance / length
                item = area_evidence.setdefault(code, {"area_id": code, "source": SOURCE, "status": status,
                                                       "level": level, "observed_at": stamp,
                                                       "loss_reason": loss_reason if points is None else None,
                                                       "distance_m": 0.0, "estimated_minutes": 0.0})
                item["distance_m"] += distance
                item["estimated_minutes"] += duration
                if points is not None:
                    observed_distance += distance
                    observed_time += duration
                    weighted_points += duration * points
                else:
                    losses[loss_reason] += distance
                    loss_times[loss_reason] += duration
        has_missing_geometry = any(w["distance_m"] is None for w in walks)
        has_stale = any(e["status"] == "stale" for e in area_evidence.values())
        status = ("available" if observed_time else "stale" if has_stale else
                  "unknown" if walks or missing_first or missing_last else "not_applicable")
        if status == "unknown" and walks and not area_evidence and not has_missing_geometry:
            status = "unsupported" if all(w["reason"] == "outside_observation_areas" for w in walks) else "unknown"
        reasons = []
        if missing_first or missing_last:
            reasons.append("missing_access_walk")
        if has_missing_geometry:
            reasons.append("missing_walk_geometry_or_duration")
        if any(w["unmapped_distance_m"] and w["unmapped_distance_m"] > 1e-6 for w in walks):
            reasons.append("outside_or_ambiguous_area")
        if has_stale:
            reasons.append("stale_observation")
        if any(e["status"] == "unknown" for e in area_evidence.values()):
            reasons.append("observation_unavailable")
        loss_distances = {reason: round(losses.get(reason, 0.0), 2) for reason in LOSS_REASONS}
        loss_minutes = {reason: round(loss_times.get(reason, 0.0), 2) for reason in LOSS_REASONS}
        results.append({"candidate_id": candidate_id, "status": status, "missing_reasons": reasons,
                        "provided_walk_distance_m": round(whole_distance, 2),
                        "provided_walk_minutes": round(whole_time, 2),
                        "observed_walk_distance_m": round(observed_distance, 2),
                        "observed_walk_minutes": round(observed_time, 2),
                        "distance_coverage": round(observed_distance / whole_distance, 4) if whole_distance and not has_missing_geometry else None,
                        "time_coverage": round(observed_time / whole_time, 4) if whole_time and not has_missing_geometry else None,
                        "p_partial_score": round(weighted_points / observed_time, 2) if observed_time else None,
                        "first_access_walk_missing": missing_first, "last_access_walk_missing": missing_last,
                        "whole_route_coverage_known": not (missing_first or missing_last or has_missing_geometry),
                        "loss_distance_m": loss_distances, "loss_minutes": loss_minutes,
                        "mapping_balance_error_m": round(sum(w.get("mapping_balance_error_m", 0.0) for w in walks), 6),
                        "unquantified_missing_walk_count": sum(w["distance_m"] is None for w in walks)
                            + int(missing_first) + int(missing_last),
                        "areas": list(area_evidence.values()), "legs": walks})
    return results
