"""Read shared traffic snapshots for route reference information, without scoring."""

import asyncio
from datetime import datetime, timedelta
from math import cos, radians
from typing import Any, Mapping

from api.providers.route_base import KST
from api.providers.traffic_incidents import INCIDENT_TTL_S, Incident, UticSnapshotStore

NEAR_ROUTE_M = 200
MAX_REFERENCE_ITEMS = 5


def _point(value: object) -> tuple[float, float] | None:
    if (not isinstance(value, (tuple, list)) or len(value) != 2
            or any(isinstance(part, bool) or not isinstance(part, (float, int)) for part in value)):
        return None
    lat, lng = value
    return (float(lat), float(lng)) if 33 <= lat <= 39 and 124 <= lng <= 132 else None


def _segment_distance_m(point: tuple[float, float], start: tuple[float, float], end: tuple[float, float]) -> float:
    scale_x = 111_320 * cos(radians(point[0]))
    px, py = point[1] * scale_x, point[0] * 111_320
    ax, ay = start[1] * scale_x, start[0] * 111_320
    bx, by = end[1] * scale_x, end[0] * 111_320
    length_sq = (bx - ax) ** 2 + (by - ay) ** 2
    fraction = max(0.0, min(1.0, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / length_sq)) if length_sq else 0.0
    return ((px - ax - fraction * (bx - ax)) ** 2 + (py - ay - fraction * (by - ay)) ** 2) ** 0.5


def _segments(candidate):
    # Expand each segment box conservatively over the accepted Korean latitude range.
    dy = NEAR_ROUTE_M / 111_320
    dx = dy / cos(radians(39))
    for leg in candidate.get("legs", []):
        if not isinstance(leg, Mapping) or leg.get("mode") not in ("bus", "car"):
            continue
        path = leg.get("path")
        if not isinstance(path, list):
            continue
        points = [_point(value) for value in path]
        for a, b in zip(points, points[1:]):
            if a and b:
                yield (min(a[0], b[0])-dy, max(a[0], b[0])+dy,
                       min(a[1], b[1])-dx, max(a[1], b[1])+dx, a, b)


def _distance_to_route(item: Incident, segments) -> float | None:
    point = _point((item.lat, item.lng))
    if point is None:
        return None
    return min((_segment_distance_m(point, a, b) for south, north, west, east, a, b in segments
                if south <= item.lat <= north and west <= item.lng <= east), default=None)


def _empty(status):
    return {"status": status, "source": "police_utic", "observed_at": None, "items": []}


def _has_road(candidate):
    for leg in candidate.get("legs", []):
        if not isinstance(leg, Mapping) or leg.get("mode") not in ("bus", "car"):
            continue
        path = leg.get("path")
        if isinstance(path, list) and any(_point(a) and _point(b) for a, b in zip(path, path[1:])):
            return True
    return False


async def prepare_incidents(candidates, store: UticSnapshotStore | None, *, now=None):
    """Read once per ready route. Keep only bounded public details, never geometry."""
    results = {c["candidate_id"]: _empty("unsupported") for c in candidates}
    roads = [c for c in candidates if _has_road(c)]
    if not roads:
        return results
    status = "unknown"
    if store is not None:
        try:
            async with asyncio.timeout(0.2):
                reading = await store.read()
                if reading is not None:
                    stamp = now or datetime.now(KST)
                    results.update(await asyncio.to_thread(_match_all, roads, reading, stamp))
                    return results
        except TimeoutError:
            status = "timeout"
        except Exception:
            status = "failed"
    for c in roads:
        results[c["candidate_id"]] = _empty(status)
    return results


def _match_all(roads, reading, stamp):
    return {c["candidate_id"]: _match(c, reading, stamp) for c in roads}


async def route_reference_incidents(candidate, store, *, now=None):
    return (await prepare_incidents([{**candidate, "candidate_id": "single"}], store, now=now))["single"]


def selected_incidents(reference, *, now):
    if not reference:
        return _empty("unknown")
    if reference["status"] != "available":
        return reference
    stamp = datetime.fromisoformat(reference["observed_at"])
    if not timedelta(0) <= now - stamp <= timedelta(seconds=2 * INCIDENT_TTL_S):
        return {**reference, "status": "stale", "items": []}
    return {**reference, "valid_until": (stamp + timedelta(seconds=2 * INCIDENT_TTL_S)).isoformat(),
            "items": [item for item in reference["items"]
                      if not item["end_at"] or datetime.fromisoformat(item["end_at"]) > now]}


def _match(candidate, reading, current):
    age = current - reading.observed_at
    if age < timedelta(0) or age > timedelta(seconds=2 * INCIDENT_TTL_S):
        return {"status": "stale", "source": "police_utic", "observed_at": reading.observed_at.isoformat(), "items": []}
    segments = list(_segments(candidate))
    nearby = []
    for item in reading.items:
        if item.start_at is not None and item.start_at > current:
            continue
        if item.end_at is not None and item.end_at <= current:
            continue
        distance = _distance_to_route(item, segments)
        if distance is not None and distance <= NEAR_ROUTE_M:
            nearby.append((distance, item))
    return {
        "status": "available", "source": "police_utic", "observed_at": reading.observed_at.isoformat(),
        "items": [{"type": item.type, "title": item.title, "distance_m": round(distance),
                   "start_at": item.start_at.isoformat() if item.start_at else None,
                   "end_at": item.end_at.isoformat() if item.end_at else None,
                   "impact": "nearby_unverified"}
                  for distance, item in sorted(nearby, key=lambda pair: pair[0])[:MAX_REFERENCE_ITEMS]],
    }
