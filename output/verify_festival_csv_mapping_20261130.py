"""Read-only mapping audit of the 2026-11-30 festival CSV against ohyun cb3da74."""

import csv
import json
import subprocess
import sys
import types
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CSV = Path(r"C:\Users\82109\Downloads\festivals_coords_20261130.csv")
AREAS = ROOT / "backend/api/data/seoul_areas.json"
MAPPINGS = ROOT / "backend/api/data/seoul_crowd_mapping.json"
OUT = ROOT / "output/festival_csv_mapping_20261130.json"


def load_ohyun_areas():
    source = subprocess.check_output(
        ["git", "show", "cb3da74:backend/api/services/seoul_areas.py"],
        cwd=ROOT, text=True, encoding="utf-8",
    )
    module = types.ModuleType("ohyun_seoul_areas_snapshot")
    module.__file__ = str(ROOT / "backend/api/services/seoul_areas.py")
    sys.modules[module.__name__] = module
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


def main():
    area_module = load_ohyun_areas()
    catalog = area_module.load_catalog()
    mapping_rows = json.loads(MAPPINGS.read_text(encoding="utf-8"))["festivals"]
    prior = {row["festival_id"]: row for row in mapping_rows}
    human_reasons = {"multiple_sites_or_route", "venue_to_confirm", "missing_venue_name"}
    with CSV.open(encoding="utf-8-sig", newline="") as file:
        all_rows = list(csv.DictReader(file))
    public = [row for row in all_rows if row["region_code"] == "SEOUL"
              and row["category"] == "festival" and row["source_class_level2"] == "EV01"
              and row["review_status"] == "approved" and row["published_at"]]
    results = []
    counts = Counter()
    for row in public:
        lat, lng = float(row["latitude"]), float(row["longitude"])
        classification = area_module.classify_areas(lat, lng, catalog.areas)
        previous = prior.get(row["festival_id"])
        same_location = bool(previous and previous.get("lat") is not None and previous.get("lng") is not None
                             and previous.get("region_code") == row["region_code"]
                             and area_module.point_distance_m(float(previous["lat"]), float(previous["lng"]), lat, lng) <= 100)
        reviewed = bool(same_location and (human_reasons.intersection(previous.get("reasons", []))
                         or any(c.get("approved_at") and not c.get("approved") for c in previous.get("candidates", []))))
        lat_scale, lng_scale = area_module._lat_lng_scales(lat)
        nearby = []
        for area in catalog.areas:
            distances = [area_module._polygon_distance(poly, lat, lng, lat_scale, lng_scale)
                         for poly in area.polygons]
            if distances:
                distance = min(distance for distance, _ in distances)
                if 0 < distance <= 500:
                    nearby.append({"area_code": area.code, "distance_m": round(distance, 1)})
        nearby.sort(key=lambda item: (item["distance_m"], item["area_code"]))
        spatial_status = ("inside" if classification.auto_areas else
                          "boundary_review" if classification.near_boundary else "outside")
        status = ("human_review_excluded" if reviewed else
                  "auto_inside" if classification.auto_areas else
                  "boundary_review" if classification.near_boundary else "outside")
        counts[status] += 1
        counts["spatial_" + spatial_status] += 1
        if nearby:
            counts["nearby_500m_festivals"] += 1
            if spatial_status == "outside":
                counts["outside_with_500m_candidate"] += 1
        results.append({"festival_id": row["festival_id"], "title": row["title"],
                        "lat": lat, "lng": lng, "status": status, "spatial_status": spatial_status,
                        "auto_area_codes": [area.code for area in classification.auto_areas] if not reviewed else [],
                        "nearby_500m_candidates": nearby})
    report = {"csv_rows": len(all_rows), "public_seoul_rows": len(public),
              "public_missing_coordinates": sum(not r["latitude"] or not r["longitude"] for r in public),
              "area_count": len(catalog.areas), "rule_commit": "cb3da74",
              "counts": dict(counts), "festivals": results}
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "festivals"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
