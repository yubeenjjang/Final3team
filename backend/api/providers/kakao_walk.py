"""Optional, short-lived Kakao access-walk enrichment for transit candidates."""

import threading
from collections import OrderedDict
from math import isfinite
from time import monotonic
from typing import Any, Callable

from api.providers.quota import QuotaGuard
from api.providers.route_base import ProviderError, minutes
from api.services.metro_station_access import match_station
from api.services.seoul_areas import point_distance_m

MAX_WALK_LOOKUPS = 2  # at most two supplemental walking route calls per journey
_CACHE_SECONDS = 60
_MAX_CACHE_ENTRIES = 128
_ENDPOINT_TOLERANCE_M = 40
_cache: OrderedDict[tuple[float, ...], tuple[float, dict[str, Any] | None, str | None, float | None]] = OrderedDict()
_lock = threading.Lock()


def _point(value: object) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    lat, lng = value
    if (type(lat) not in (int, float) or type(lng) not in (int, float)
            or not isfinite(lat) or not isfinite(lng) or not (-90 <= lat <= 90)
            or not (-180 <= lng <= 180)):
        return None
    return float(lat), float(lng)


def _near(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return point_distance_m(*a, *b) <= _ENDPOINT_TOLERANCE_M


def _walk_leg_result(body: object, start: tuple[float, float], end: tuple[float, float]
                     ) -> tuple[dict[str, Any] | None, str | None]:
    """Accept measured geometry or return a coordinate-free rejection reason."""
    if not isinstance(body, dict):
        return None, "invalid_response"
    if body.get("status") != "OK":
        return None, f"api_{body['status'].lower()}" if body.get("status") in {
            "SAME_POINT", "START_LINK_NOT_FOUND", "END_LINK_NOT_FOUND", "TOO_MANY_SEARCH_LINK",
            "TOO_FAR_AWAY", "ROUTE_RESULT_NOT_FOUND",
        } else "api_status_error"
    route = body.get("route")
    if not isinstance(route, dict):
        return None, "invalid_response"
    props = route.get("properties")
    legs = route.get("legs")
    if not isinstance(props, dict) or not isinstance(legs, list) or not legs:
        return None, "invalid_response"
    distance, seconds = props.get("totalDistance"), props.get("totalTime")
    if (type(distance) not in (int, float) or type(seconds) not in (int, float)
            or not isfinite(distance) or not isfinite(seconds) or distance <= 0 or seconds <= 0):
        return None, "invalid_distance_or_time"
    path: list[list[float]] = []
    for leg in legs:
        if not isinstance(leg, dict) or not isinstance(leg.get("steps"), list) or not leg["steps"]:
            return None, "invalid_response"
        for step in leg["steps"]:
            if not isinstance(step, dict):
                return None, "invalid_response"
            raw = step.get("path")
            points = raw.get("points") if isinstance(raw, dict) else None
            if not isinstance(points, list) or len(points) < 2:
                return None, "missing_step_geometry"
            normalized = [_point([item[1], item[0]]) if isinstance(item, (list, tuple)) and len(item) == 2
                          else None for item in points]
            if any(point is None for point in normalized):
                return None, "invalid_step_coordinates"
            if path and point_distance_m(*path[-1], *normalized[0]) > 5:
                return None, "disconnected_steps"
            path.extend([list(point) for point in normalized])
    if len(path) < 2:
        return None, "missing_step_geometry"
    if not _near(start, tuple(path[0])):
        return None, "start_mismatch"
    if not _near(end, tuple(path[-1])):
        return None, "end_mismatch"
    geometry_m = sum(point_distance_m(*a, *b) for a, b in zip(path, path[1:]))
    if (geometry_m <= 0 or geometry_m > distance * 1.25 or geometry_m < distance * 0.8
            or distance < point_distance_m(*start, *end) * 0.9):
        return None, "distance_mismatch"
    return {"mode": "walk", "duration_min": minutes(seconds), "path": path,
            "distance_m": round(distance), "source": "kakao_walk"}, None


def _walk_leg(body: dict[str, Any], start: tuple[float, float], end: tuple[float, float]) -> dict[str, Any] | None:
    """Keep the existing parser contract for callers needing only geometry."""
    return _walk_leg_result(body, start, end)[0]


def affiliate_walk_leg_result(body: object, start: tuple[float, float], end: tuple[float, float]
                              ) -> tuple[dict[str, Any] | None, str | None]:
    """Parse the documented affiliate walking shape through the existing safety checks.

    This is an offline adapter only. The affiliate endpoint needs a separate
    contract and is not called by the current route service.
    """
    if not isinstance(body, dict) or not isinstance(body.get("routes"), list) or len(body["routes"]) != 1:
        return None, "invalid_affiliate_response"
    route = body["routes"][0]
    if not isinstance(route, dict) or route.get("result_code") != 0:
        return None, "affiliate_route_unavailable"
    summary, sections = route.get("summary"), route.get("sections")
    if not isinstance(summary, dict) or not isinstance(sections, list) or not sections:
        return None, "invalid_affiliate_response"
    steps = []
    for section in sections:
        roads = section.get("roads") if isinstance(section, dict) else None
        if not isinstance(roads, list) or not roads:
            return None, "missing_step_geometry"
        for road in roads:
            vertices = road.get("vertexes") if isinstance(road, dict) else None
            if not isinstance(vertices, list) or len(vertices) < 4 or len(vertices) % 2:
                return None, "missing_step_geometry"
            steps.append({"path": {"points": [vertices[index:index + 2]
                                               for index in range(0, len(vertices), 2)]}})
    legacy_shape = {"status": "OK", "route": {
        "properties": {"totalDistance": summary.get("distance"), "totalTime": summary.get("duration")},
        "legs": [{"steps": steps}],
    }}
    walk, reason = _walk_leg_result(legacy_shape, start, end)
    if walk is not None:
        walk["source"] = "kakao_affiliate_walk"
    return walk, reason


def _rejected_endpoint_gap_m(body: object, target: tuple[float, float], *, first: bool) -> float | None:
    """Return only the measured endpoint gap; never expose or fill missing geometry."""
    if not isinstance(body, dict) or not isinstance(body.get("route"), dict):
        return None
    legs = body["route"].get("legs")
    if not isinstance(legs, list) or not legs:
        return None
    leg = legs[0] if first else legs[-1]
    steps = leg.get("steps") if isinstance(leg, dict) else None
    if not isinstance(steps, list) or not steps:
        return None
    step = steps[0] if first else steps[-1]
    path = step.get("path") if isinstance(step, dict) else None
    points = path.get("points") if isinstance(path, dict) else None
    if not isinstance(points, list) or not points:
        return None
    raw = points[0] if first else points[-1]
    point = _point([raw[1], raw[0]]) if isinstance(raw, (list, tuple)) and len(raw) == 2 else None
    return round(point_distance_m(*target, *point), 2) if point is not None else None


def enrich_access_walks(
    candidates: list[dict[str, object]], origin: tuple[float, float], destination: tuple[float, float],
    get: Callable[[str, dict[str, float]], dict[str, Any]], quota: QuotaGuard,
    *, festival_side: str | None = None, max_lookups: int = MAX_WALK_LOOKUPS,
) -> int:
    """Mutate only verified missing first/last walks; cache lasts one minute."""
    remaining = max(0, min(MAX_WALK_LOOKUPS, max_lookups))
    initial = remaining
    for candidate in candidates:
        legs = candidate.get("legs")
        if not isinstance(legs, list) or not legs:
            continue
        diagnostics = candidate.get("access_walk_diagnostics")
        if not isinstance(diagnostics, dict):
            diagnostics = {}
            candidate["access_walk_diagnostics"] = diagnostics

        def record(side: str, status: str, reason: str | None = None, **details: object) -> None:
            diagnostics[side] = {"status": status, "reason": reason, **details}

        had_unmeasured_walk = candidate.get("walk_m") is None and any(
            isinstance(leg, dict) and leg.get("mode") == "walk" for leg in legs
        )
        sides = (festival_side == "first",) if festival_side in ("first", "last") else (True, False)
        for first in sides:
            side = "first" if first else "last"
            if (first and legs[0].get("mode") == "walk") or (not first and legs[-1].get("mode") == "walk"):
                if side not in diagnostics:
                    record(side, "provided")
                continue
            transit = legs[0] if first else legs[-1]
            transit_path = transit.get("path")
            if not isinstance(transit_path, list) or not transit_path:
                record(side, "unobserved", "transit_path_missing")
                continue
            endpoint = _point(transit_path[0] if first else transit_path[-1])
            if endpoint is None:
                record(side, "unobserved", "transit_endpoint_invalid")
                continue
            if transit.get("mode") == "subway":
                stops = transit.get("stops")
                if not isinstance(stops, list) or not stops:
                    record(side, "unobserved", "station_stop_missing")
                    continue
                stop = stops[0] if first else stops[-1]
                if not isinstance(stop, dict):
                    record(side, "unobserved", "station_stop_missing")
                    continue
                try:
                    station_match = match_station(
                        {"name": stop.get("name"), "lat": endpoint[0], "lng": endpoint[1]}, transit.get("line"),
                    )
                except (OSError, ValueError, KeyError):
                    record(side, "unobserved", "station_catalog_unavailable")
                    continue
                if not isinstance(station_match, dict) or station_match.get("status") != "matched":
                    # A path endpoint is a proxy for a station, not proof of an entrance.
                    record(side, "unobserved", "station_match_failed")
                    continue
            start, end = (origin, endpoint) if first else (endpoint, destination)
            if _point(start) is None or _point(end) is None:
                record(side, "unobserved", "request_endpoint_invalid")
                continue
            if _near(start, end):
                record(side, "unobserved", "same_point")
                continue
            key = (*start, *end)
            with _lock:
                cached = _cache.get(key)
                if cached is not None and cached[0] <= monotonic():
                    del _cache[key]
                    cached = None
                if cached is not None:
                    _cache.move_to_end(key)
                    walk, reason, gap_m = cached[1], cached[2], cached[3]
                    source = "cache"
                else:
                    if remaining <= 0:
                        record(side, "unobserved", "request_budget_exceeded")
                        continue
                    try:
                        if not quota.try_acquire("kakao_walk"):
                            record(side, "unobserved", "quota_exceeded")
                            continue
                    except (OSError, ValueError, KeyError):
                        record(side, "unobserved", "quota_unavailable")
                        continue
                    remaining -= 1
                    source = "api"
                    gap_m = None
                    try:
                        body = get("/v2/routing/walk", {"start_x": start[1], "start_y": start[0],
                                                       "end_x": end[1], "end_y": end[0]})
                        walk, reason = _walk_leg_result(body, start, end)
                        if reason == "start_mismatch":
                            gap_m = _rejected_endpoint_gap_m(body, start, first=True)
                        elif reason == "end_mismatch":
                            gap_m = _rejected_endpoint_gap_m(body, end, first=False)
                    except ProviderError as error:
                        walk, reason = None, f"api_{error.kind}"
                    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
                        walk = None
                        reason = "api_request_failed"
                    # Keep failures briefly too: another candidate must not
                    # repeat the same failed upstream request in this search.
                    _cache[key] = (monotonic() + _CACHE_SECONDS, walk, reason, gap_m)
                    while len(_cache) > _MAX_CACHE_ENTRIES:
                        _cache.popitem(last=False)
            if walk is None:
                record(side, "unobserved", reason, **({"connection_gap_m": gap_m} if gap_m is not None else {}))
                continue
            if first:
                legs.insert(0, dict(walk))
            else:
                legs.append(dict(walk))
            prior = candidate.get("walk_m")
            if type(prior) is int:
                candidate["walk_m"] = prior + walk["distance_m"]
            elif not had_unmeasured_walk:
                candidate["walk_m"] = walk["distance_m"]
            record(side, "added", source=source, distance_m=walk["distance_m"],
                   duration_min=walk["duration_min"])
        candidate["walk_m_scope"] = "whole_route" if (
            legs[0].get("mode") == "walk" and legs[-1].get("mode") == "walk"
            and type(candidate.get("walk_m")) is int
            and not any(
                before.get("mode") in {"bus", "subway"} and after.get("mode") in {"bus", "subway"}
                for before, after in zip(legs, legs[1:])
            )
        ) else "provided_segments_only"
    return initial - remaining
