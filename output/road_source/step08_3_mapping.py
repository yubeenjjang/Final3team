"""Reproduce one real public BIS line subsection against the saved TOPIS sample."""

import asyncio
import json
from datetime import datetime
from pathlib import Path

from api.services.bus_route_link_map import load_bus_route_catalog, match_bus_leg
from api.services.topis_road_catalog import load_topis_links
from api.services.topis_road_collection import TopisRoadCollector
from api.services.seoul_areas import point_distance_m


folder = Path(__file__).resolve().parent
root = folder.parents[1]
roads = load_topis_links(folder / "service_links.csv", folder / "standard_links.csv",
                         folder / "service_link_vertices.csv")
road_by_id = {item["standard_link_id"]: item for item in roads}
bus = load_bus_route_catalog(folder)
saved = json.loads((root / "backend/tests/routes/fixtures/topis_traffic_real_sanitized.json").read_text(encoding="utf-8-sig"))

# Published line 3412: boarding 124000176, via 124000178, alighting 124000040.
# Bus path below is reconstructed from public road links, not a provider response.
link_ids = ("1240021400", "1240021600")
path = []
for code in link_ids:
    for point in road_by_id[code]["path"]:
        if not path or path[-1] != point:
            path.append(point)
stop_ids = ("124000176", "124000178", "124000040")
leg = {"mode": "bus", "route_id": "100100224", "line": "3412", "path": path,
       "distance_m": sum(point_distance_m(*a, *b) for a, b in zip(path, path[1:])),
       "stops": [{"id": code, "lat": bus.stop_locations[code][0], "lng": bus.stop_locations[code][1]}
                 for code in stop_ids]}
match = match_bus_leg(leg, bus, road_by_id)

async def fetch(service_id):
    # Reconstruct only the whitelisted fields from the actual sanitized response.
    from xml.etree import ElementTree as ET
    root = ET.Element("TrafficInfo")
    result = ET.SubElement(root, "RESULT")
    ET.SubElement(result, "CODE").text = saved["result_code"]
    for item in saved["rows"]:
        if item["fields"]["link_id"] != service_id:
            continue
        row = ET.SubElement(root, "row")
        for key, value in item["fields"].items():
            ET.SubElement(row, key).text = value
    return ET.tostring(root)


async def run():
    collector = TopisRoadCollector(roads, fetch, lambda: True)
    return await collector.collect_boarded([{"candidate_id": "public_3412_subsection", "legs": [leg]}], bus,
                                           now=datetime.fromisoformat(saved["received_at"]))


result = asyncio.run(run())
report = {"sample": "public BIS full interior links only, not a saved A04 journey",
          "route_id": leg["route_id"], "stop_ids": stop_ids,
          "mapping_status": match["status"], "mapping_reason": match["reason"],
          "interior_link_ids": [item["standard_link_id"] for item in match["links"]],
          "synthetic_callback_count": result["external_api_calls"], "live_api_calls": 0,
          "observation": result["candidate_road_observations"][0]}
(folder / "step08_3_mapping_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"mapping_status": report["mapping_status"],
                  "interior_link_ids": report["interior_link_ids"],
                  "distance_coverage": report["observation"]["distance_coverage"],
                  "time_coverage": report["observation"]["time_coverage"]}, ensure_ascii=False))
