"""Offline evidence only: public link CSVs versus the saved synthetic TMAP fixture."""

import json
from pathlib import Path

from api.services.topis_road_catalog import load_topis_links
from api.services.utic_road_flow import map_bus_candidates, resolve_standard_link_segments


root = Path(__file__).resolve().parents[2]
folder = Path(__file__).resolve().parent
links = load_topis_links(folder / "service_links.csv", folder / "standard_links.csv",
                         folder / "service_link_vertices.csv")
fixture = json.loads((root / "backend/tests/routes/fixtures/tmap_seoul.json").read_text(encoding="utf-8"))
itinerary = fixture["metaData"]["plan"]["itineraries"][0]
bus = next(leg for leg in itinerary["legs"] if leg["mode"] == "BUS")
path = [[float(lat), float(lng)] for lng, lat in (pair.split(",") for pair in bus["passShape"]["linestring"].split())]
candidate = {"candidate_id": "saved_synthetic_tmap", "legs": [{"mode": "bus", "duration_min": bus["sectionTime"] / 60,
                                                               "path": path}]}
proofs = resolve_standard_link_segments([candidate], links)
result = map_bus_candidates([candidate], {}, proofs)[0]
geometry_only = {}
for grade in ("일반도로", "교량", "지하차도", "터널", "고가차도"):
    trial = {"candidate_id": "saved_synthetic_tmap", "legs": [{**candidate["legs"][0],
                                                                    "verified_road_grade": grade}]}
    found = resolve_standard_link_segments([trial], links)["saved_synthetic_tmap"][0]
    geometry_only[grade] = sum(proof is not None for proof in found)
report = {"source": "T-DATA public CSVs and saved synthetic TMAP fixture", "api_calls": 0,
          "catalog_links": len(links), "bus_segments": len(path) - 1,
          "verified_distance_coverage": result["distance_coverage"],
          "verified_time_coverage": result["time_coverage"],
          "geometry_only_segment_matches_by_assumed_grade": geometry_only,
          "note": "Saved TMAP coordinates are synthetic; assumed grades are not evidence and never count as observed."}
(folder / "mapping_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
