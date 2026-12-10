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

MAX_WALK_LOOKUPS = 4
_CACHE_SECONDS = 60
_MAX_CACHE_ENTRIES = 128
_ENDPOINT_TOLERANCE_M = 40
_cache: OrderedDict[tuple[float, ...], tuple[float, dict[str, Any]]] = OrderedDict()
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


def _walk_leg(body: dict[str, Any], start: tuple[float, float], end: tuple[float]) -> dict[str, Any] | None:
    """Accept only measured geometry and matching endpoints; never synthesize a segment."""
    if not isinstance(body, dict) or body.get("status") != "OK":
        return None
    route = body.get("route")
    if not isinstance(route, dict):
        return None
    props = route.get("properties")
    legs = route.get("legs")
    if not isinstance(props, dict) or not isinstance(legs, list) or not legs:
        return None
    distance, seconds = props.get("totalDistance"), props.get("totalTime")
    if (type(distance) not in (int, float) or type(seconds) not in (int, float)
            or not isfinite(distance) or not isfinite(seconds) or distance <= 0 or seconds <= 0):
        return None
    path: list[list[float]] = []
    for leg in legs:
        if not isinstance(leg, dict) or not isinstance(leg.get("steps"), list) or not leg["steps"]:
            return None
        for step in leg["steps"]:
            if not isinstance(step, dict):
                return None
            raw = step.get("path")
            points = raw.get("points") if isinstance(raw, dict) else None
            if not isinstance(points, list) or len(points) < 2:
                return None
            normalized = [_point([item[1], item[0]]) if isinstance(item, (list, tuple)) and len(item) == 2
                          else None for item in points]
            if any(point is None for point in normalized):
                return None
            if path and point_distance_m(*path[-1], *normalized[0]) > 5:
                return None
            path.extend([list(point) for point in normalized])
    if len(path) < 2 or not _near(start, tuple(path[0])) or not _near(end, tuple(path[-1])):
        return None
    geometry_m = sum(point_distance_m(*a, *b) for a, b in zip(path, path[1:]))
    if (geometry_m <= 0 or geometry_m > distance * 1.25 or geometry_m < distance * 0.8
            or distance < point_distance_m(*start, *end) * 0.9):
        return None
    return {"mode": "walk", "duration_min": minutes(seconds), "path": path,
            "distance_m": round(distance), "source": "kakao_walk"}


def enrich_access_walks(
    candidates: list[dict[str, object]], origin: tuple[float, float], destination: tuple[float, float],
    get: Callable[[str, dict[str, float]], dict[str, Any]], quota: QuotaGuard,
) -> None:
    """Mutate only verified missing first/last walks; cache lasts one minute."""
    remaining = MAX_WALK_LOOKUPS
    for candidate in candidates:
        legs = candidate.get("legs")
        if not isinstance(legs, list) or not legs:
            continue
        had_unmeasured_walk = candidate.get("walk_m") is None and any(
            isinstance(leg, dict) and leg.get("mode") == "walk" for leg in legs
        )
        for first in (True, False):
            if (first and legs[0].get("mode") == "walk") or (not first and legs[-1].get("mode") == "walk"):
                continue
            transit = legs[0] if first else legs[-1]
            transit_path = transit.get("path")
            if not isinstance(transit_path, list) or not transit_path:
                continue
            endpoint = _point(transit_path[0] if first else transit_path[-1])
            if endpoint is None:
                continue
            if transit.get("mode") == "subway":
                stops = transit.get("stops")
                if not isinstance(stops, list) or not stops:
                    continue
                stop = stops[0] if first else stops[-1]
                if not isinstance(stop, dict):
                    continue
                try:
                    station_match = match_station(
                        {"name": stop.get("name"), "lat": endpoint[0], "lng": endpoint[1]}, transit.get("line"),
                    )
                except (OSError, ValueError, KeyError):
                    continue
                if not isinstance(station_match, dict) or station_match.get("status") != "matched":
                    # A path endpoint is a proxy for a station, not proof of an entrance.
                    continue
            start, end = (origin, endpoint) if first else (endpoint, destination)
            if _near(start, end):
                continue
            key = (*start, *end)
            with _lock:
                cached = _cache.get(key)
                if cached is not None and cached[0] <= monotonic():
                    del _cache[key]
                    cached = None
                if cached is not None:
                    _cache.move_to_end(key)
                    walk = cached[1]
                else:
                    if remaining <= 0:
                        continue
                    try:
                        if not quota.try_acquire("kakao_walk"):
                            continue
                    except (OSError, ValueError, KeyError):
                        continue
                    remaining -= 1
                    try:
                        body = get("/v2/routing/walk", {"start_x": start[1], "start_y": start[0],
                                                       "end_x": end[1], "end_y": end[0]})
                        walk = _walk_leg(body, start, end)
                    except (ProviderError, OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
                        walk = None
                    if walk is not None:
                        _cache[key] = (monotonic() + _CACHE_SECONDS, walk)
                        while len(_cache) > _MAX_CACHE_ENTRIES:
                            _cache.popitem(last=False)
            if walk is None:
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
        candidate["walk_m_scope"] = "whole_route" if (
            legs[0].get("mode") == "walk" and legs[-1].get("mode") == "walk"
        ) else "provided_segments_only"
