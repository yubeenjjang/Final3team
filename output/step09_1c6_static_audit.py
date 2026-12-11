"""Rank independent public BIS boarding intervals with complete TOPIS 1:N groups.

This is source-only potential; no Kakao path or current TOPIS reading is inferred.
"""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from api.services.bus_route_link_map import load_bus_route_catalog
from api.services.seoul_areas import point_distance_m
from api.services.topis_boarded_catalog import load_topis_boarded_groups
from api.services.topis_road_catalog import load_topis_links


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "output" / "road_source"
files = [SOURCE / name for name in (
    "bus_routes.csv", "bus_stops.csv", "bus_route_nodes.csv", "bus_route_links.csv",
    "service_links.csv", "standard_links.csv", "service_link_vertices.csv")]
fingerprints = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
one = load_topis_links(files[4], files[5], files[6])
groups, _ = load_topis_boarded_groups(files[4], files[5], files[6], one)
bus = load_bus_route_catalog(SOURCE)
by_first = defaultdict(list)
for group in groups:
    by_first[group["standard_link_ids"][0]].append(group)

ranked = []
for route_id, stops in bus.stops.items():
    route_name = bus.names.get(route_id, "")
    if (route_id not in bus.links or len(stops) < 6 or not route_name.isdecimal()
            or not 100 <= int(route_name) <= 5999):
        continue
    links = bus.links[route_id]
    for first in range(0, len(stops) - 5, 4):
        last = min(first + 18, len(stops) - 1)
        board, alight = stops[first], stops[last]
        if any("가상" in (bus.stop_names.get(stop[1]) or "") for stop in (board, alight)):
            continue
        if board[2] >= alight[2] or board[1] == alight[1]:
            continue
        a = bus.stop_locations.get(board[1])
        b = bus.stop_locations.get(alight[1])
        if a is None or b is None or not 2500 <= point_distance_m(*a, *b) <= 12000:
            continue
        interior = [(seq, code) for seq, code in links if board[2] < seq < alight[2]]
        if not interior or [seq for seq, _ in interior] != list(range(board[2] + 1, alight[2])):
            continue
        complete = []
        for i, (_, code) in enumerate(interior):
            for group in by_first.get(code, []):
                ids = group["standard_link_ids"]
                if [item[1] for item in interior[i:i + len(ids)]] == ids:
                    complete.append((i, group["service_link_id"], len(ids)))
        if len(complete) < 2:
            continue
        ranked.append({"route_id": route_id, "route_name": bus.names.get(route_id),
                       "board_stop_name": bus.stop_names.get(board[1]),
                       "alight_stop_name": bus.stop_names.get(alight[1]),
                       "straight_line_m": round(point_distance_m(*a, *b)),
                       "board_latlng": list(a), "alight_latlng": list(b),
                       "complete_group_occurrences": len(complete),
                       "complete_group_unique_services": len({item[1] for item in complete}),
                       "interior_link_count": len(interior),
                       "group_positions": [item[0] for item in complete[:8]]})
ranked.sort(key=lambda row: (-row["complete_group_occurrences"], row["interior_link_count"], row["route_id"]))
result = {"basis": "existing public BIS/TOPIS CSV; no provider path validation",
          "source_sha256": fingerprints, "eligible_one_to_one": len(one),
          "eligible_one_to_many": len(groups), "candidate_count": len(ranked),
          "top_candidates": ranked[:20], "api_calls": 0}
(ROOT / "output" / "step09_1c6_static_audit_result.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({key: value for key, value in result.items() if key != "source_sha256"}, ensure_ascii=False))
