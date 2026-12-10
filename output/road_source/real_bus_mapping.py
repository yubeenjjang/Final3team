"""Offline public bus-route link sample joined to the sanitized TOPIS snapshot.

This validates published bus line links, not a particular user's A04 itinerary.
"""

import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from api.services.topis_road_catalog import load_topis_links
from api.services.utic_road_flow import map_bus_candidates, normalize_records


root = Path(__file__).resolve().parents[2]
folder = Path(__file__).resolve().parent
catalog = load_topis_links(folder / "service_links.csv", folder / "standard_links.csv",
                           folder / "service_link_vertices.csv")
by_standard = {link["standard_link_id"]: link for link in catalog}
with (folder / "bus_route_links.csv").open(encoding="utf-8-sig", newline="") as stream:
    routes = defaultdict(list)
    for raw in csv.DictReader(stream):
        row = {name.lstrip("\ufeff"): value.lstrip("\ufeff") for name, value in raw.items()}
        routes[row["노선ID"]].append(row)

saved = json.loads((root / "backend/tests/routes/fixtures/topis_traffic_real_sanitized.json").read_text(encoding="utf-8-sig"))
when = datetime.fromisoformat(saved["received_at"])
assert saved["result_code"] == "INFO-000" and saved["sanitized_fields_only"] is True
observations = normalize_records([{
    "standard_link_id": row["fields"]["link_id"],
    "service_link_id": row["fields"]["link_id"],
    "speed_kmh": float(row["fields"]["prcs_spd"]),
    "travel_time_s": float(row["fields"]["prcs_trv_time"]),
    "observed_at": saved["received_at"], "time_basis": "response_received_at",
} for row in saved["rows"]], now=when)

candidates = []
proofs = {}
continuity = {}
for route_id, low, high in (("100100224", 29, 32), ("100100591", 243, 245)):
    selected = sorted((row for row in routes[route_id] if low <= int(row["링크순번"]) <= high),
                      key=lambda row: int(row["링크순번"]))
    assert len(selected) == high - low + 1
    links = [by_standard[row["링크ID"]] for row in selected]
    connected = all(a["end_node_id"] == b["start_node_id"] for a, b in zip(links, links[1:]))
    continuity[route_id] = connected
    assert connected
    legs = []
    leg_proofs = []
    for link in links:
        legs.append({"mode": "bus", "path": link["path"], "duration_min": None})
        proof = {key: link[key] for key in ("standard_link_id", "start_node_id", "end_node_id", "road_grade")}
        leg_proofs.append([proof] * (len(link["path"]) - 1))
    candidates.append({"candidate_id": route_id, "legs": legs})
    proofs[route_id] = leg_proofs

mapped = map_bus_candidates(candidates, observations, proofs)
report = {"source": "public Seoul bus route-link and TOPIS road-link files",
          "route_kind": "published bus line subsections, not user journey itineraries",
          "snapshot_time_basis": "response_received_at; source measurement time absent",
          "api_calls_this_analysis": 0, "public_route_link_identity_matches": sum(len(x["legs"]) for x in candidates),
          "public_route_link_total": sum(len(x["legs"]) for x in candidates),
          "node_continuity": continuity,
          "unique_road_links_for_two_routes": len({proof["standard_link_id"] for route in proofs.values()
                                              for leg in route for proof in leg}),
          "candidates": [{key: value for key, value in item.items() if key not in ("observations", "unobserved_reasons")}
                         for item in mapped],
          "note": "Distance coverage uses one saved TOPIS response; bus time coverage is unavailable without measured leg time."}
(folder / "real_bus_mapping_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
