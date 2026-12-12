"""Aggregate public ID and 40m OSM proximity evidence; no service API calls."""
import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "open_data" / "python_deps"))
sys.path.insert(0, str(ROOT.parent / "backend"))
from pyproj import Transformer  # noqa: E402
from api.services.access_connection_points import load_exit_candidates, load_official_crosswalk  # noqa: E402
from api.services.metro_station_access import _line, _name, load_stations  # noqa: E402
from step09_1d4bc_osm_offline_probe import WalkWays, distance, inside, PBF  # noqa: E402


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        next(reader, None)
        for raw in reader:
            yield [value.lstrip("\ufeff").strip() for value in raw]


def proximity(points, graph):
    buckets = defaultdict(list)
    for node in graph.nodes:
        point = graph.nodes[node]["point"]
        buckets[(int(point[0] * 1000), int(point[1] * 1000))].append(point)
    within = 0
    for point in points:
        lat, lng = int(point[0] * 1000), int(point[1] * 1000)
        nearest = min((distance(point, p) for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                       for p in buckets.get((lat + dy, lng + dx), ())), default=float("inf"))
        within += nearest <= 40
    return {"points_in_fixed_bbox": len(points), "node_within_40m": within,
            "rate": round(within / len(points), 4) if points else None,
            "scope": "fixed central Seoul bbox; proximity only, not walking connection"}


def main():
    folder = ROOT / "open_data"
    master = {row["station_id"]: row for row in load_stations()}
    crosswalk = load_official_crosswalk(folder)
    exits = load_exit_candidates(folder)
    crosswalk_rows = sum(map(len, crosswalk.values()))
    verified = {}
    reasons = Counter()
    for code, station in master.items():
        rows_for_code = crosswalk.get(code, ())
        matches = [row for row in rows_for_code if _name(row["name"]) == _name(station["name"])
                   and row["api_line"].isdecimal()
                   and _line(station["line"]) == row["api_line"] + "호선"]
        if len(matches) == 1:
            verified[matches[0]["station_id_10"]] = station
            reasons["verified_name_line_id"] += 1
        else:
            reasons["no_unique_name_line_id"] += 1
    counts = {"master_rows": len(master), "crosswalk_rows": crosswalk_rows,
              "crosswalk_unique_codes": len(crosswalk), "official_id_name_line": dict(reasons),
              "exit_station_ids": len(exits), "exit_rows": sum(map(len, exits.values())),
              "verified_stations_with_exits": sum(code in exits for code in verified),
              "verified_exit_rows": sum(len(exits.get(code, ())) for code in verified)}

    bis_node, bis_ars = defaultdict(list), defaultdict(list)
    for row in rows(ROOT / "road_source" / "bus_stops.csv"):
        try:
            point = (float(row[11]), float(row[10]))
        except (IndexError, ValueError):
            continue
        if not (37 <= point[0] <= 38 and 126 <= point[1] <= 128):
            continue
        bis_node[row[0]].append(point)
        if len(row) > 3 and row[3]:
            bis_ars[row[3].zfill(5)].append(point)
    related = list(rows(folder / "metro_entrances_and_stops.csv"))
    direct = Counter()
    for row in related:
        if len(row) < 3:
            continue
        node = bis_node.get(row[2], ())
        ars = bis_ars.get(row[2].zfill(5), ()) if row[2].isdecimal() else ()
        direct["node_id_unique" if len(node) == 1 else "node_id_multiple" if node else "node_id_none"] += 1
        direct["ars_unique" if len(ars) == 1 else "ars_multiple" if ars else "ars_none"] += 1
    counts["entrance_stop_relation_rows"] = len(related)
    counts["relation_stop_id_matches"] = dict(direct)
    counts["stnid_is_not_bis_ars"] = "prior audit: 0/4945 numeric collisions within 300m"

    crs = {}
    for epsg in (5181, 5174, 2097):
        transform = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
        distances = []
        for code, station in verified.items():
            for item in exits.get(code, ()):
                lng, lat = transform.transform(item["projected_x"], item["projected_y"])
                if 36 < lat < 39 and 125 < lng < 129:
                    distances.append(distance((lat, lng), (station["lat"], station["lng"])))
        crs[str(epsg)] = {"independently_id_joined_exit_rows": len(distances),
                          "within_500m_station_center": sum(value <= 500 for value in distances),
                          "median_station_center_m": round(statistics.median(distances), 2) if distances else None}
    counts["candidate_crs_center_checks"] = crs
    counts["official_exit_crs_confirmed"] = False

    graph = WalkWays()
    graph.apply_file(str(PBF), locations=True)
    bus_points = [values[0] for values in bis_node.values() if len(values) == 1 and inside(values[0])]
    counts["osm_bus_stop_proximity"] = {
        "strict": proximity(bus_points, graph.strict),
        "extended": proximity(bus_points, graph.extended),
    }
    transform = Transformer.from_crs("EPSG:5181", "EPSG:4326", always_xy=True)
    projected_exits = []
    for code in verified:
        for item in exits.get(code, ()):
            lng, lat = transform.transform(item["projected_x"], item["projected_y"])
            if inside((lat, lng)):
                projected_exits.append((lat, lng))
    counts["osm_exit_proximity_provisional_5181"] = {
        "strict": proximity(projected_exits, graph.strict),
        "extended": proximity(projected_exits, graph.extended),
        "official_crs_unconfirmed": True,
    }
    counts["service_api_calls"] = 0
    target = ROOT / "step09_1d4c1_offline_audit_result.json"
    target.write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    main()
