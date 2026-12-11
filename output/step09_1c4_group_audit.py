"""Reproduce conservative 1:N potential from existing public files only."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from api.services.bus_route_link_map import load_bus_route_catalog
from api.services.topis_boarded_catalog import load_topis_boarded_groups
from api.services.topis_road_catalog import load_topis_links


ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "output" / "road_source"
paths = [FOLDER / name for name in ("service_links.csv", "standard_links.csv", "service_link_vertices.csv")]
one = load_topis_links(*paths)
groups, rejected = load_topis_boarded_groups(*paths, one)
bus = load_bus_route_catalog(FOLDER)
by_first = defaultdict(list)
for group in groups:
    by_first[group["standard_link_ids"][0]].append(group)

routes = {}
for route_id in ("100100075", "100900003", "100100021"):
    sequence = bus.links[route_id]
    one_ids = {link["standard_link_id"] for link in one}
    one_matches = sum(code in one_ids for _, code in sequence)
    complete = [(i, group) for i, (_, code) in enumerate(sequence)
                for group in by_first.get(code, [])
                if [item[1] for item in sequence[i:i + len(group["standard_link_ids"])]]
                == group["standard_link_ids"]]
    group_ids = {code for _, group in complete for code in group["standard_link_ids"]}
    routes[route_id] = {"full_route_link_occurrences": len(sequence),
                        "one_to_one_link_occurrences": one_matches,
                        "complete_one_to_many_group_occurrences": len(complete),
                        "complete_one_to_many_service_links": len({group["service_link_id"] for _, group in complete}),
                        "standard_ids_in_complete_groups": len(group_ids),
                        "unmatched_reason_counts_for_unique_route_ids":
                        dict(Counter(rejected[code] for code in {item[1] for item in sequence} if code in rejected))}

report = {"basis": "public full-route CSVs, not the saved actual boarding intervals",
          "external_service_api_calls": 0,
          "one_to_one_services": len(one),
          "eligible_one_to_many_services": len(groups),
          "standard_ids_in_eligible_groups": len({code for group in groups for code in group["standard_link_ids"]}),
          "public_full_route_potential": routes,
          "actual_saved_kakao_leg_count": 12, "actual_saved_identified_leg_count": 4,
          "actual_replayable_boarding_intervals": 0,
          "actual_verified_one_to_many_mappings": None,
          "fresh_topis_observation_coverage": None}
target = ROOT / "output" / "step09_1c4_group_audit_result.json"
target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
