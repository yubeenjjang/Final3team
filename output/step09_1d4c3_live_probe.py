"""One approved Kakao transit request; persist aggregate diagnostics only."""
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
RESULT = ROOT / "output" / "step09_1d4c3_live_probe_result.json"
MARKER = ROOT / "output" / ".step09_1d4c3_live_probe_attempted"
if RESULT.exists() or MARKER.exists():
    raise SystemExit("one_shot_probe_already_attempted")
for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if line.startswith("KAKAO_REST_API_KEY="):
        os.environ["KAKAO_REST_API_KEY"] = line.partition("=")[2].strip().strip('"').strip("'")
if not os.environ.get("KAKAO_REST_API_KEY"):
    raise SystemExit("key_missing_no_call")
os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"

from api.providers.kakao import KakaoClient
from api.providers.route_base import KST, RouteQuery
from api.services.access_connection_points import default_data_folder, subway_entrance_points, verified_bus_points
from api.services.bus_route_identity import identify_bus_leg
from api.services.bus_route_link_map import load_bus_route_catalog
from api.services.osm_walk_graph import WalkGraph, citydata_geometry, default_cache

ORIGIN = (37.5663, 126.9779)  # public City Hall vicinity
DESTINATION = (37.4979, 127.0276)  # public Gangnam Station vicinity
calls = 0
original_send = KakaoClient._send


def one_send(self, client, method, url, headers, params, body):
    global calls
    if url.path != "/v2/routing/publictraffic" or calls:
        raise RuntimeError("unapproved_api_call_blocked")
    calls += 1
    return original_send(self, client, method, url, headers, params, body)


KakaoClient._send = one_send
report = {"sample": "public City Hall vicinity to Gangnam Station vicinity",
          "queried_at_kst": datetime.now(KST).isoformat(), "api_calls": {"kakao_transit": 0, "other": 0},
          "status": "attempted", "candidate_count": 0, "missing_first": 0, "missing_last": 0,
          "bus_legs": 0, "subway_legs": 0, "bis_identified": 0,
          "bis_failure_reasons": {}, "bus_connection_status": {},
          "subway_entrance_status": {}, "osm_first_status": {}, "osm_last_status": {},
          "osm_reference_only_citydata": {}, "restored_access_walk_count": 0,
          "actual_p_coverage_before": None, "actual_p_coverage_after": None,
          "actual_s_coverage_before": None, "actual_s_coverage_after": None}

try:
    MARKER.write_text("attempted\n", encoding="utf-8")
    provider = KakaoClient()
    route = provider.query(RouteQuery(ORIGIN, DESTINATION))
    candidates = route.candidates
    report["status"] = "response_normalized"
    report["candidate_count"] = len(candidates)
    graph = WalkGraph(default_cache())
    folder = ROOT / "output" / "road_source"
    catalog = load_bus_route_catalog(folder)
    bus_status, subway_status = Counter(), Counter()
    osm_first, osm_last, geometry = Counter(), Counter(), Counter()
    for candidate in candidates:
        legs = candidate.get("legs") or []
        if not legs:
            continue
        first_missing = legs[0].get("mode") != "walk"
        last_missing = legs[-1].get("mode") != "walk"
        report["missing_first"] += int(first_missing)
        report["missing_last"] += int(last_missing)
        for index, leg in enumerate(legs):
            if leg.get("mode") == "bus":
                report["bus_legs"] += 1
                identity = identify_bus_leg(leg, catalog)
                if identity["status"] == "identified":
                    report["bis_identified"] += 1
                    connection = verified_bus_points(leg, identity, folder, catalog)
                    bus_status[connection["status"] if connection["status"] == "points_verified"
                               else connection["reason"]] += 1
                else:
                    report["bis_failure_reasons"][identity["reason"]] = (
                        report["bis_failure_reasons"].get(identity["reason"], 0) + 1)
                    connection = {"points": []}
                roles = []
                if first_missing and index == 0:
                    roles.append("board")
                if last_missing and index == len(legs) - 1:
                    roles.append("alight")
                for role in roles:
                    point = next((p for p in connection["points"] if p["role"] == role), None)
                    if point:
                        start = ORIGIN if role == "board" else (point["lat"], point["lng"])
                        end = (point["lat"], point["lng"]) if role == "board" else DESTINATION
                        assessed = graph.find(start, end)
                        (osm_first if role == "board" else osm_last)[assessed["status"]] += 1
                        if assessed.get("path"):
                            geo = citydata_geometry(assessed["path"])
                            geometry["reference_lines_with_citydata_area"] += int(bool(geo["area_codes"]))
                    else:
                        (osm_first if role == "board" else osm_last)["verified_boarding_point_absent"] += 1
            elif leg.get("mode") == "subway":
                report["subway_legs"] += 1
                stops = leg.get("stops") or []
                if len(stops) >= 2:
                    for stop in (stops[0], stops[-1]):
                        check = subway_entrance_points(stop, leg.get("line"), default_data_folder())
                        subway_status[check["reason"]] += 1
                else:
                    subway_status["station_stops_missing"] += 1
                if first_missing and index == 0:
                    osm_first["entrance_coordinate_unconfirmed"] += 1
                if last_missing and index == len(legs)-1:
                    osm_last["entrance_coordinate_unconfirmed"] += 1
    report["bus_connection_status"] = dict(bus_status)
    report["subway_entrance_status"] = dict(subway_status)
    report["osm_first_status"] = dict(osm_first)
    report["osm_last_status"] = dict(osm_last)
    report["osm_reference_only_citydata"] = dict(geometry)
except Exception as exc:
    report["status"] = "failed"
    report["failure_type"] = type(exc).__name__
finally:
    report["api_calls"]["kakao_transit"] = calls
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
