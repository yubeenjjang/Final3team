"""Offline public entrance/stop ID and candidate CRS audit; no API calls."""
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "open_data" / "python_deps"))
from pyproj import Transformer  # noqa: E402
from step09_1d4bc_osm_offline_probe import distance  # noqa: E402


def rows(name):
    with (ROOT / "open_data" / name).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        next(reader)
        return [[cell.lstrip("\ufeff").strip() for cell in row] for row in reader]


def main():
    with (ROOT / "road_source" / "bus_stops.csv").open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        next(reader)
        stops = {}
        for row in reader:
            try:
                ars = row[3].lstrip("\ufeff").zfill(5)
                point = (float(row[11].lstrip("\ufeff")), float(row[10].lstrip("\ufeff")))
                if ars.isdigit() and len(ars) == 5:
                    stops.setdefault(ars, []).append(point)
            except (ValueError, IndexError):
                pass
    entrances = rows("metro_nearby_stop_exits.csv")
    station_stops = rows("metro_entrances_and_stops.csv")
    buckets = {}
    for values in stops.values():
        for lat, lon in values:
            buckets.setdefault((int(lat * 200), int(lon * 200)), []).append((lat, lon))
    pairs = []
    for row in entrances:
        try:
            stop_id = row[3].zfill(5)
            x, y = float(row[6]), float(row[7])
            if stop_id in stops and 100000 < x < 400000 and 300000 < y < 700000:
                pairs.append((x, y, stops[stop_id], float(row[5]) if row[5] else None))
        except (ValueError, IndexError):
            pass
    crs = {}
    for epsg in (5181, 5174, 2097, 5186):
        transformer = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
        distances = []
        spatial_distances = []
        for x, y, matches, _ in pairs:
            lon, lat = transformer.transform(x, y)
            if 36 < lat < 39 and 125 < lon < 129:
                distances.append(min(distance((lat, lon), stop) for stop in matches))
                nearby = [point for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                          for point in buckets.get((int(lat * 200) + dy, int(lon * 200) + dx), ())]
                if nearby:
                    spatial_distances.append(min(distance((lat, lon), stop) for stop in nearby))
        crs[str(epsg)] = {"usable_pairs": len(distances), "median_exit_to_stop_m": round(statistics.median(distances), 2) if distances else None,
                          "within_300m": sum(d <= 300 for d in distances),
                          "spatial_nearest_stop_pairs": len(spatial_distances),
                          "spatial_nearest_stop_median_m": round(statistics.median(spatial_distances), 2) if spatial_distances else None,
                          "spatial_nearest_stop_within_100m": sum(d <= 100 for d in spatial_distances)}
    station_ids_a = {row[0] for row in station_stops if row}
    station_ids_b = {row[1] for row in entrances if len(row) > 1}
    result = {"entrance_near_stop_rows": len(entrances), "station_stop_rows": len(station_stops),
              "entrance_rows_with_numeric_id_collision_to_bis_ars": len(pairs),
              "station_id_overlap": len(station_ids_a & station_ids_b),
              "station_id_unique_a": len(station_ids_a), "station_id_unique_b": len(station_ids_b),
              "candidate_crs_join_diagnostics": crs,
              "crs_officially_confirmed": False, "actual_kakao_access_walk_restored": 0,
              "service_api_calls": 0}
    (ROOT / "step09_1d4bc_entrance_audit_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
