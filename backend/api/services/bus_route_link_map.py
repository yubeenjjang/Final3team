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
    stop_ars_ids: dict[str, str] = field(default_factory=dict)


def load_bus_route_catalog(folder: Path) -> BusRouteLinkCatalog:
    names = {row["노선ID"]: row["노선명"].strip() for row in _rows(folder / "bus_routes.csv")}
    links: dict[str, list[tuple[int, str]]] = defaultdict(list)
    stops: dict[str, list[tuple[int, str, int]]] = defaultdict(list)
    locations = {}
    stop_names = {}
    stop_ars_ids = {}
    for row in _rows(folder / "bus_stops.csv"):
        stop_id = (row.get("정류장ID") or "").strip()
        if stop_id and row.get("정류장명"):
            stop_names[stop_id] = row["정류장명"].strip()
        ars_raw = (row.get("정류장번호") or "").strip()
        if stop_id and ars_raw and ars_raw != "-":
            stop_ars_ids[stop_id] = ars_raw
        try:
            lat, lng = float(row["좌표Y"]), float(row["좌표X"])
            if isfinite(lat) and isfinite(lng) and 37 <= lat <= 38 and 126 <= lng <= 128:
                locations[stop_id] = (lat, lng)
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
                               {key: sorted(value) for key, value in stops.items()}, locations, stop_names,
                               stop_ars_ids)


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
            if other is link or other["road_grade"] == link["road_grade"]:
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
                  road_links: Mapping[str, Mapping[str, Any]], *, allow_inferred: bool = False,
                  unmatched_reasons: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return only full interior links of a uniquely identified boarding interval."""
    route_id = leg.get("route_id")
    raw_stops = leg.get("stops")
    has_direct_ids = (isinstance(route_id, str) and isinstance(raw_stops, list) and len(raw_stops) >= 2
                      and all(isinstance(stop, Mapping) and isinstance(stop.get("id"), str)
                              for stop in raw_stops))
    inferred = False
    if not has_direct_ids and allow_inferred:
        # The identifier checks the original provider path against BIS stop
        # positions. Never copy BIS positions into provider stop objects.
        from api.services.bus_route_identity import identify_bus_leg

        identity = identify_bus_leg(leg, bus)
        if identity["status"] != "identified":
            return {"status": "unobserved", "reason": identity["reason"], "links": []}
        route_id = identity["route_id"]
        stop_ids = identity["stop_ids"]
        inferred = True
    def unobserved(reason: str) -> dict[str, Any]:
        return {"status": "unobserved", "reason": reason, "links": [],
                "identity_source": "bis_inferred" if inferred else "provider_direct" if has_direct_ids else None}
    if not isinstance(route_id, str) or route_id not in bus.names:
        return unobserved("route_id_unmatched")
    if not inferred and (not isinstance(leg.get("line"), str) or leg["line"].strip() != bus.names[route_id]):
        return unobserved("route_name_mismatch")
    if not inferred and (not isinstance(raw_stops, list) or len(raw_stops) < 2 or any(
            not isinstance(stop, Mapping) or not isinstance(stop.get("id"), str) for stop in raw_stops)):
        return unobserved("stop_ids_missing")
    if not inferred:
        stop_ids = [stop["id"] for stop in raw_stops]
    ordered = bus.stops.get(route_id, [])
    occurrences = [ordered[index:index + len(stop_ids)] for index in range(len(ordered) - len(stop_ids) + 1)
                   if [item[1] for item in ordered[index:index + len(stop_ids)]] == stop_ids]
    if len(occurrences) != 1:
        return unobserved("ambiguous_or_missing_stop_sequence")
    selected_stops = occurrences[0]
    if len({item[1] for item in selected_stops}) != len(selected_stops):
        return unobserved("repeated_stop_on_loop")
    for raw, (_, code, _) in zip(raw_stops, selected_stops):
        position = bus.stop_locations.get(code)
        if position is None:
            return unobserved("stop_position_missing")
        if inferred:
            # The original provider path already supplied independent spatial
            # evidence in identify_bus_leg; BIS coordinates are not re-used
            # as fabricated provider stop coordinates here.
            continue
        if not isinstance(raw.get("lat"), (int, float)) or not isinstance(raw.get("lng"), (int, float)):
            return unobserved("stop_position_missing")
        if point_distance_m(*position, raw["lat"], raw["lng"]) > 80:
            return unobserved("stop_position_mismatch")
    first_seq, last_seq = selected_stops[0][2], selected_stops[-1][2]
    if first_seq >= last_seq:
        return unobserved("invalid_travel_direction")
    route_links = [(seq, code) for seq, code in bus.links.get(route_id, []) if first_seq < seq < last_seq]
    if not route_links or [seq for seq, _ in route_links] != list(range(first_seq + 1, last_seq)):
        return unobserved("no_complete_interior_links")
    path = leg.get("path")
    if not isinstance(path, list) or len(path) < 2:
        return unobserved("missing_bus_geometry")
    # TOPIS publishes an explicit service-link -> standard-link relation.
    # A BIS link may use either published ID. Resolve only a unique relation;
    # all geometry, direction and road-grade checks below still apply.
    by_service: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    by_group_first: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    group_members: set[str] = set()
    for item in road_links.values():
        group = item.get("standard_link_ids")
        if isinstance(group, list) and len(group) > 1:
            by_group_first[group[0]].append(item)
            group_members.update(group)
            continue
        service_id = item.get("service_link_id")
        if isinstance(service_id, str):
            by_service[service_id].append(item)
    matched = []
    used_services = set()
    offset = 0
    while offset < len(route_links):
        seq, code = route_links[offset]
        direct = road_links.get(code)
        aliases = by_service.get(code, [])
        if len(aliases) > 1:
            return unobserved("link_identifier_ambiguous")
        choices = {item.get("standard_link_id"): item for item in aliases}
        if direct is not None and direct.get("standard_link_id") == code:
            choices[code] = direct
        groups = by_group_first.get(code, [])
        if len(choices) + len(groups) > 1:
            return unobserved("link_identifier_ambiguous")
        link = next(iter(choices.values()), None)
        if groups:
            link = groups[0]
            standard_ids = link["standard_link_ids"]
            if len(route_links) - offset < len(standard_ids):
                return unobserved("partial_service_link")
            if [item[1] for item in route_links[offset:offset + len(standard_ids)]] != standard_ids:
                return unobserved("service_standard_sequence_mismatch")
        if link is None:
            if code in group_members:
                return unobserved("partial_service_link")
            return unobserved((unmatched_reasons or {}).get(code, "link_absent_from_topis_source"))
        if matched and matched[-1]["end_node_id"] != link["start_node_id"]:
            return unobserved("link_direction_disconnected")
        if _grade_ambiguous(link, road_links):
            return unobserved("road_grade_ambiguous")
        if not _near_route(link["path"], path):
            return unobserved("route_geometry_or_grade_unverified")
        if groups:
            from api.services.bus_route_identity import _position_on_path
            provider_points = [(float(point[0]), float(point[1])) for point in path]
            progress = [_position_on_path((float(point[0]), float(point[1])), provider_points)[1]
                        for point in link["path"]]
            if progress[-1] <= progress[0] + 1 or any(b + 1 < a for a, b in zip(progress, progress[1:])):
                return unobserved("service_path_direction_mismatch")
        if link["service_link_id"] in used_services:
            return unobserved("repeated_service_link_on_leg")
        used_services.add(link["service_link_id"])
        matched.append({"sequence": seq, "id_match_basis":
                        "standard_link_group" if groups else
                        "standard_link_id" if code == link["standard_link_id"] else "service_link_id", **link})
        offset += len(link["standard_link_ids"]) if groups else 1
    return {"status": "mapped", "reason": None, "links": matched,
            "boundary_links_excluded": 2, "board_stop_id": stop_ids[0], "alight_stop_id": stop_ids[-1],
            "identity_source": "bis_inferred" if inferred else "provider_direct"}
