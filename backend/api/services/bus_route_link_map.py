"""Conservative boarding-to-alighting road link match from public Seoul BIS CSVs."""

import csv
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from typing import Any

from api.services.route_road_mapping import _near_segment, _xy
from api.services.seoul_areas import point_distance_m


def _rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for raw in csv.DictReader(stream):
            yield {key.lstrip("\ufeff"): (value or "").lstrip("\ufeff") for key, value in raw.items()}


@dataclass
class BusRouteLinkCatalog:
    names: dict[str, str]
    links: dict[str, list[tuple[int, str]]]
    stops: dict[str, list[tuple[int, str, int]]]
    stop_locations: dict[str, tuple[float, float]]
    stop_names: dict[str, str] = field(default_factory=dict)


def load_bus_route_catalog(folder: Path) -> BusRouteLinkCatalog:
    names = {row["노선ID"]: row["노선명"].strip() for row in _rows(folder / "bus_routes.csv")}
    links: dict[str, list[tuple[int, str]]] = defaultdict(list)
    stops: dict[str, list[tuple[int, str, int]]] = defaultdict(list)
    locations = {}
    stop_names = {}
    for row in _rows(folder / "bus_stops.csv"):
        if row.get("정류장ID") and row.get("정류장명"):
            stop_names[row["정류장ID"]] = row["정류장명"].strip()
        try:
            lat, lng = float(row["좌표Y"]), float(row["좌표X"])
            if isfinite(lat) and isfinite(lng) and 37 <= lat <= 38 and 126 <= lng <= 128:
                locations[row["정류장ID"]] = (lat, lng)
        except (KeyError, ValueError):
            continue
    for row in _rows(folder / "bus_route_links.csv"):
        try:
            links[row["노선ID"]].append((int(row["링크순번"]), row["링크ID"]))
        except (KeyError, ValueError):
            continue
    for row in _rows(folder / "bus_route_nodes.csv"):
        if row.get("노드ID") not in locations:
            continue
        try:
            stops[row["노선ID"]].append((int(row["노드순번"]), row["노드ID"], int(row["링크순번"])))
        except (KeyError, ValueError):
            continue
    return BusRouteLinkCatalog(names, {key: sorted(value) for key, value in links.items()},
                               {key: sorted(value) for key, value in stops.items()}, locations, stop_names)


def _near_route(link_path: Sequence[Sequence[float]], route_path: Sequence[Sequence[float]]) -> bool:
    """Require the official link line to follow the provider path in the same direction."""
    if len(route_path) < 2 or len(link_path) < 2:
        return False
    try:
        for a, b in zip(link_path, link_path[1:]):
            midpoint = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            ax, ay = _xy((a[0], a[1]), midpoint[0])
            bx, by = _xy((b[0], b[1]), midpoint[0])
            best = min((_near_segment(midpoint, x, y, (bx - ax, by - ay))
                        for x, y in zip(route_path, route_path[1:])), default=(float("inf"), 180.0))
            if best[0] > 20 or best[1] > 30:
                return False
    except (TypeError, ValueError, IndexError, ZeroDivisionError):
        return False
    return True


def _grade_ambiguous(link: Mapping[str, Any], road_links: Mapping[str, Mapping[str, Any]]) -> bool:
    """A second 2D road at another level makes the bus lane unprovable."""
    line = link["path"]
    for a, b in zip(line, line[1:]):
        midpoint = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        for other in road_links.values():
            if other["standard_link_id"] == link["standard_link_id"] or other["road_grade"] == link["road_grade"]:
                continue
            points = other["path"]
            for start, end in zip(points, points[1:]):
                if not (min(start[0], end[0]) - 0.0004 <= midpoint[0] <= max(start[0], end[0]) + 0.0004
                        and min(start[1], end[1]) - 0.0004 <= midpoint[1] <= max(start[1], end[1]) + 0.0004):
                    continue
                distance, _ = _near_segment(midpoint, start, end, (1, 0))
                if distance <= 20:
                    return True
    return False


def match_bus_leg(leg: Mapping[str, Any], bus: BusRouteLinkCatalog,
                  road_links: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Return only full interior links of a uniquely identified boarding interval."""
    route_id = leg.get("route_id")
    if not isinstance(route_id, str) or route_id not in bus.names:
        return {"status": "unobserved", "reason": "route_id_unmatched", "links": []}
    if not isinstance(leg.get("line"), str) or leg["line"].strip() != bus.names[route_id]:
        return {"status": "unobserved", "reason": "route_name_mismatch", "links": []}
    raw_stops = leg.get("stops")
    if not isinstance(raw_stops, list) or len(raw_stops) < 2 or any(
            not isinstance(stop, Mapping) or not isinstance(stop.get("id"), str) for stop in raw_stops):
        return {"status": "unobserved", "reason": "stop_ids_missing", "links": []}
    stop_ids = [stop["id"] for stop in raw_stops]
    ordered = bus.stops.get(route_id, [])
    occurrences = [ordered[index:index + len(stop_ids)] for index in range(len(ordered) - len(stop_ids) + 1)
                   if [item[1] for item in ordered[index:index + len(stop_ids)]] == stop_ids]
    if len(occurrences) != 1:
        return {"status": "unobserved", "reason": "ambiguous_or_missing_stop_sequence", "links": []}
    selected_stops = occurrences[0]
    if len({item[1] for item in selected_stops}) != len(selected_stops):
        return {"status": "unobserved", "reason": "repeated_stop_on_loop", "links": []}
    for raw, (_, code, _) in zip(raw_stops, selected_stops):
        position = bus.stop_locations.get(code)
        if position is None or not isinstance(raw.get("lat"), (int, float)) or not isinstance(raw.get("lng"), (int, float)):
            return {"status": "unobserved", "reason": "stop_position_missing", "links": []}
        if point_distance_m(*position, raw["lat"], raw["lng"]) > 80:
            return {"status": "unobserved", "reason": "stop_position_mismatch", "links": []}
    first_seq, last_seq = selected_stops[0][2], selected_stops[-1][2]
    if first_seq >= last_seq:
        return {"status": "unobserved", "reason": "invalid_travel_direction", "links": []}
    route_links = [(seq, code) for seq, code in bus.links.get(route_id, []) if first_seq < seq < last_seq]
    if not route_links or [seq for seq, _ in route_links] != list(range(first_seq + 1, last_seq)):
        return {"status": "unobserved", "reason": "no_complete_interior_links", "links": []}
    path = leg.get("path")
    if not isinstance(path, list) or len(path) < 2:
        return {"status": "unobserved", "reason": "missing_bus_geometry", "links": []}
    matched = []
    for seq, code in route_links:
        link = road_links.get(code)
        if link is None or link.get("standard_link_id") != code:
            return {"status": "unobserved", "reason": "standard_link_unmatched", "links": []}
        if matched and matched[-1]["end_node_id"] != link["start_node_id"]:
            return {"status": "unobserved", "reason": "link_direction_disconnected", "links": []}
        if _grade_ambiguous(link, road_links):
            return {"status": "unobserved", "reason": "road_grade_ambiguous", "links": []}
        if not _near_route(link["path"], path):
            return {"status": "unobserved", "reason": "route_geometry_or_grade_unverified", "links": []}
        matched.append({"sequence": seq, **link})
    return {"status": "mapped", "reason": None, "links": matched,
            "boundary_links_excluded": 2, "board_stop_id": stop_ids[0], "alight_stop_id": stop_ids[-1]}
