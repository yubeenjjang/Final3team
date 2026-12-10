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


def _distance_to_route(item: Incident, candidate: Mapping[str, Any]) -> float | None:
    point = (item.lat, item.lng)
    distances = []
    for leg in candidate.get("legs", []):
        if not isinstance(leg, Mapping) or leg.get("mode") not in ("bus", "car"):
            continue
        path = leg.get("path")
        if not isinstance(path, list):
            continue
        points = [_point(value) for value in path]
        distances.extend(_segment_distance_m(point, a, b) for a, b in zip(points, points[1:])
                         if a is not None and b is not None)
    return min(distances) if distances else None


async def route_reference_incidents(
    candidate: Mapping[str, Any], store: UticSnapshotStore | None, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Use the existing UTIC snapshot only; proximity does not prove route impact."""
    if not any(_point(point) is not None for leg in candidate.get("legs", [])
               if isinstance(leg, Mapping) and leg.get("mode") in ("bus", "car")
               for point in (leg.get("path") if isinstance(leg.get("path"), list) else [])):
        return {"status": "unsupported", "source": "police_utic", "observed_at": None, "items": []}
    if store is None:
        return {"status": "unknown", "source": "police_utic", "observed_at": None, "items": []}
    try:
        async with asyncio.timeout(0.2):
            reading = await store.read()
    except TimeoutError:
        return {"status": "timeout", "source": "police_utic", "observed_at": None, "items": []}
    except Exception:
        return {"status": "failed", "source": "police_utic", "observed_at": None, "items": []}
    if reading is None:
        return {"status": "unknown", "source": "police_utic", "observed_at": None, "items": []}
    current = now or datetime.now(KST)
    age = current - reading.observed_at
    if age < timedelta(0) or age > timedelta(seconds=2 * INCIDENT_TTL_S):
        return {"status": "stale", "source": "police_utic", "observed_at": reading.observed_at.isoformat(), "items": []}
    nearby = []
    for item in reading.items:
        if item.start_at is not None and item.start_at > current:
            continue
        if item.end_at is not None and item.end_at < current:
            continue
        distance = _distance_to_route(item, candidate)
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
