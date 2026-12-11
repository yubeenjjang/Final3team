"""Offline OSM public-point feasibility probe; never restores a provider walk leg."""
import csv
import hashlib
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "open_data" / "python_deps"))
sys.path.insert(0, str(ROOT.parent / "backend"))

import networkx as nx  # noqa: E402
import osmium  # noqa: E402

from api.services.seoul_areas import classify_areas, load_catalog  # noqa: E402
from api.services.route_walk_population import _crossings  # noqa: E402

PBF = ROOT / "open_data" / "seoul-non-military.osm.pbf"
ORIGIN = (37.5734095, 126.9769211)  # existing fixed, public Gwanghwamun sample
DESTINATION = (37.556228, 126.972135)  # official Seoul Station master center, not entrance
BBOX = (37.54, 37.59, 126.95, 127.00)
STRICT = {"footway", "pedestrian", "path", "steps", "corridor"}
ADDITIONAL = {"living_street", "residential", "service"}


def distance(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    v = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(v)))


def inside(p):
    return BBOX[0] <= p[0] <= BBOX[1] and BBOX[2] <= p[1] <= BBOX[3]


class WalkWays(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.strict = nx.Graph()
        self.extended = nx.Graph()
        self.way_counts = {"strict": 0, "extended_only": 0, "rejected": 0}
        self.crossing_ways = 0
        self.tunnel_ways = 0

    def way(self, way):
        tags = way.tags
        kind = tags.get("highway")
        if tags.get("foot") in ("no", "private") or tags.get("access") in ("no", "private"):
            self.way_counts["rejected"] += 1
            return
        selected = "strict" if kind in STRICT else "extended_only" if kind in ADDITIONAL else None
        if selected is None:
            return
        nodes = []
        for item in way.nodes:
            if item.location.valid():
                point = (item.location.lat, item.location.lon)
                nodes.append((item.ref, point))
        if len(nodes) < 2:
            return
        self.way_counts[selected] += 1
        if tags.get("footway") == "crossing" or tags.get("crossing"):
            self.crossing_ways += 1
        if tags.get("tunnel") == "yes" or tags.get("location") == "underground":
            self.tunnel_ways += 1
        for a, b in zip(nodes, nodes[1:]):
            if not (inside(a[1]) and inside(b[1])):
                continue
            length = distance(a[1], b[1])
            if length <= 0:
                continue
            targets = (self.strict, self.extended) if selected == "strict" else (self.extended,)
            for graph in targets:
                graph.add_node(a[0], point=a[1])
                graph.add_node(b[0], point=b[1])
                graph.add_edge(a[0], b[0], length_m=length)


def nearest_options(graph, point):
    if not graph:
        return []
    return sorted(((n, distance(point, graph.nodes[n]["point"])) for n in graph.nodes), key=lambda x: x[1])[:16]


def public_stops_near(point, min_distance=0, limit=1):
    result = []
    with (ROOT / "road_source" / "bus_stops.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.reader(source):
            try:
                stop = (float(row[11].lstrip("\ufeff")), float(row[10].lstrip("\ufeff")))
            except (ValueError, IndexError):
                continue
            if inside(stop):
                result.append((distance(point, stop), stop))
    return [item for item in sorted(result) if item[0] >= min_distance][:limit]


def area_geometry(path, graph):
    catalog = load_catalog()
    mapped = 0.0
    losses = {"outside": 0.0, "overlap": 0.0, "boundary": 0.0}
    codes = set()
    total = 0.0
    for a_id, b_id in zip(path, path[1:]):
        a, b = graph.nodes[a_id]["point"], graph.nodes[b_id]["point"]
        length = distance(a, b)
        total += length
        cuts = _crossings(a, b, catalog.areas)
        for left, right in zip(cuts, cuts[1:]):
            mid = (left + right) / 2
            center = (a[0] + (b[0] - a[0]) * mid, a[1] + (b[1] - a[1]) * mid)
            classification = classify_areas(*center, catalog.areas, boundary_margin_m=0)
            matches = classification.auto_areas
            portion = length * (right - left)
            if len(matches) == 1:
                mapped += portion
                codes.add(matches[0].code)
            else:
                label = "overlap" if len(matches) > 1 else "boundary" if classification.near_boundary else "outside"
                losses[label] += portion
    return {"length_m": round(total, 2), "citydata_geometry_m": round(mapped, 2),
            "citydata_geometry_rate": round(mapped / total, 4) if total else None,
            "loss_m": {k: round(v, 2) for k, v in losses.items()}, "area_codes": sorted(codes),
            "fresh_rate": None, "duration_min": None}


def probe(graph, points):
    options = [nearest_options(graph, p) for p in points]
    data = {"nearest_snap_m": [round(row[0][1], 2) if row else None for row in options]}
    options = [[item for item in row if item[1] <= 40] for row in options]
    if not all(options):
        return {**data, "status": "snap_over_40m_or_absent"}
    pairs = [(left, right) for left in options[0] for right in options[1] if nx.has_path(graph, left[0], right[0])]
    if not pairs:
        return {**data, "status": "disconnected"}
    left, right = min(pairs, key=lambda pair: pair[0][1] + pair[1][1])
    path = nx.shortest_path(graph, left[0], right[0], weight="length_m")
    if len(path) < 2:
        return {**data, "status": "same_snap_node_no_route", "chosen_snap_m": [round(left[1], 2), round(right[1], 2)]}
    return {**data, "chosen_snap_m": [round(left[1], 2), round(right[1], 2)],
            "status": "self_computed_only", "nodes": len(path), **area_geometry(path, graph)}


def independent_graph_feasibility(graph):
    """Deterministic public-stop pair check, unrelated to a Kakao candidate."""
    stops = public_stops_near(ORIGIN, limit=20)
    components = {node: i for i, nodes in enumerate(nx.connected_components(graph)) for node in nodes}
    snapped = [nearest_options(graph, item[1]) for item in stops]
    for first in range(len(stops)):
        for second in range(first + 1, len(stops)):
            a, b = stops[first][1], stops[second][1]
            if not 80 <= distance(a, b) <= 500:
                continue
            if not snapped[first] or not snapped[second]:
                continue
            if snapped[first][0][1] > 40 or snapped[second][0][1] > 40:
                continue
            if components[snapped[first][0][0]] != components[snapped[second][0][0]]:
                continue
            result = probe(graph, [a, b])
            if result["status"] == "self_computed_only":
                return {"status": "self_computed_only", "stop_pair_indices": [first, second],
                        "straight_line_m": round(distance(a, b), 2), **result}
    return {"status": "no_connected_public_stop_pair_in_fixed_first_20"}


def main():
    began = time.perf_counter()
    handler = WalkWays()
    handler.apply_file(str(PBF), locations=True)
    stops = [public_stops_near(ORIGIN, min_distance=80), public_stops_near(DESTINATION)]
    anchors = [item[0][1] if item else None for item in stops]
    result = {"source": "OpenStreetMap Korea community Seoul non-military extract",
              "pbf_bytes": PBF.stat().st_size,
              "pbf_sha256": hashlib.sha256(PBF.read_bytes()).hexdigest(),
              "graph": {"strict_nodes": handler.strict.number_of_nodes(), "strict_edges": handler.strict.number_of_edges(),
                        "extended_nodes": handler.extended.number_of_nodes(), "extended_edges": handler.extended.number_of_edges(),
                        "way_counts": handler.way_counts, "crossing_way_count": handler.crossing_ways,
                        "tunnel_way_count": handler.tunnel_ways},
              "fixed_public_points": {"nearest_bus_stop_m": [round(item[0][0], 2) if item else None for item in stops]}}
    for name, graph in (("strict", handler.strict), ("extended", handler.extended)):
        result[name] = {
            "public_origin_to_nearest_public_bus_stop": probe(graph, [ORIGIN, anchors[0]]) if anchors[0] else {"status": "no_stop"},
            "nearest_public_bus_stop_to_station_center": probe(graph, [anchors[1], DESTINATION]) if anchors[1] else {"status": "no_stop"},
            "independent_public_stop_pair_feasibility": independent_graph_feasibility(graph),
        }
    result["elapsed_s"] = round(time.perf_counter() - began, 2)
    result["actual_kakao_access_walk_restored"] = 0
    result["actual_candidate_denominator"] = 41
    result["service_api_calls"] = 0
    (ROOT / "step09_1d4bc_osm_offline_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
