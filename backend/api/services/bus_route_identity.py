"""Identify a bus boarding interval only when public BIS names and path agree.

This yields an ID candidate for later road-link validation. It never mutates a
provider leg or supplies official stop coordinates as if the provider measured
them.
"""

from collections.abc import Mapping
from math import hypot
from typing import Any

from api.providers.bus_crowding import route_number, stop_name, MATCH_DISTANCE_M
from api.services.bus_route_link_map import BusRouteLinkCatalog
from api.services.route_road_mapping import _point, _xy
from api.services.seoul_areas import point_distance_m


def _unknown(reason: str) -> dict[str, Any]:
    return {"status": "unobserved", "reason": reason, "route_id": None, "stop_ids": []}


def _position_on_path(point: tuple[float, float], path: list[tuple[float, float]]) -> tuple[float, float]:
    """Nearest distance and cumulative progress, both in metres."""
    px, py = _xy(point, point[0])
    best = (float("inf"), 0.0)
    progress = 0.0
    for a, b in zip(path, path[1:]):
        ax, ay = _xy(a, point[0])
        bx, by = _xy(b, point[0])
        dx, dy = bx - ax, by - ay
        length = hypot(dx, dy)
        if length <= 0:
            continue
        fraction = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length**2))
        candidate = (hypot(px - ax - fraction * dx, py - ay - fraction * dy),
                     progress + fraction * length)
        if candidate[0] < best[0]:
            best = candidate
        progress += point_distance_m(*a, *b)
    return best


def identify_bus_leg(leg: Mapping[str, Any], catalog: BusRouteLinkCatalog) -> dict[str, Any]:
    """Resolve route/stop IDs from one unique ordered BIS sequence and geometry."""
    name = route_number(leg.get("line"))
    if not name:
        return _unknown("route_name_missing")
    raw_stops = leg.get("stops")
    if not isinstance(raw_stops, list) or len(raw_stops) < 2:
        return _unknown("stop_names_missing")
    names = [stop_name(stop.get("name")) if isinstance(stop, Mapping) else "" for stop in raw_stops]
    if not all(names):
        return _unknown("stop_names_missing")
    if len(set(names)) != len(names):
        return _unknown("repeated_stop_name")
    routes = [route_id for route_id, route_name in catalog.names.items() if route_number(route_name) == name]
    if not routes:
        return _unknown("route_name_unmatched")
    matches: list[tuple[str, list[tuple[int, str, int]]]] = []
    reverse_found = False
    for route_id in routes:
        ordered = catalog.stops.get(route_id, [])
        official = [stop_name(catalog.stop_names.get(item[1])) for item in ordered]
        for offset in range(len(ordered) - len(names) + 1):
            sequence = official[offset:offset + len(names)]
            if sequence == names:
                matches.append((route_id, ordered[offset:offset + len(names)]))
            elif sequence == list(reversed(names)):
                reverse_found = True
    if not matches:
        return _unknown("opposite_direction" if reverse_found else "stop_sequence_unmatched")
    if len(matches) != 1:
        return _unknown("ambiguous_route_or_stop_sequence")
    route_id, sequence = matches[0]
    ids = [item[1] for item in sequence]
    supplied_route_id = leg.get("route_id")
    if supplied_route_id is not None and supplied_route_id != route_id:
        return _unknown("provider_route_id_disagrees_with_bis")
    if any(stop.get("id") is not None and stop["id"] != code
           for stop, code in zip(raw_stops, ids, strict=True)):
        return _unknown("provider_stop_id_disagrees_with_bis")
    if len(set(ids)) != len(ids):
        return _unknown("repeated_stop_id")
    if sequence[0][2] >= sequence[-1][2]:
        return _unknown("opposite_direction")
    raw_path = leg.get("path")
    if not isinstance(raw_path, list) or len(raw_path) < 2:
        return _unknown("route_path_missing")
    path = [_point(item) for item in raw_path]
    if any(point is None for point in path):
        return _unknown("route_path_invalid")
    positions = [catalog.stop_locations.get(code) for code in ids]
    if any(position is None for position in positions):
        return _unknown("official_stop_position_missing")
    if (point_distance_m(*positions[0], *path[0]) > MATCH_DISTANCE_M
            or point_distance_m(*positions[-1], *path[-1]) > MATCH_DISTANCE_M):
        return _unknown("path_endpoint_stop_mismatch")
    progress = [_position_on_path(position, path) for position in positions]
    if any(distance > MATCH_DISTANCE_M for distance, _ in progress):
        return _unknown("stop_off_path")
    if any(next_progress <= prior_progress + 1 for (_, prior_progress), (_, next_progress)
           in zip(progress, progress[1:])):
        return _unknown("path_direction_ambiguous")
    return {"status": "identified", "reason": None, "route_id": route_id,
            "stop_ids": ids, "board_stop_id": ids[0], "alight_stop_id": ids[-1],
            "basis": "unique_bis_name_sequence_and_provider_path"}
