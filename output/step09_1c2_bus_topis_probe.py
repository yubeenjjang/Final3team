"""One approved Kakao transit call; persist aggregates only, never provider routes."""

import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from api.providers.kakao import KakaoClient
from api.providers.route_base import RouteQuery
from api.services.bus_route_link_map import load_bus_route_catalog, match_bus_leg
from api.services.seoul_areas import point_distance_m
from api.services.topis_road_catalog import load_topis_links


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "output" / "step09_1c2_bus_topis_probe_result.json"
ATTEMPT = ROOT / "output" / ".step09_1c2_kakao_attempted"
if RESULT.exists() or ATTEMPT.exists():
    raise SystemExit("Kakao probe already attempted; duplicate call refused")

folder = ROOT / "output" / "road_source"
bus = load_bus_route_catalog(folder)
roads = load_topis_links(folder / "service_links.csv", folder / "standard_links.csv",
                         folder / "service_link_vertices.csv")
by_standard = {row["standard_link_id"]: row for row in roads}
saved = json.loads((ROOT / "backend" / "tests" / "routes" / "fixtures" /
                    "topis_traffic_real_sanitized.json").read_text(encoding="utf-8"))
saved_service_ids = {row["fields"]["link_id"] for row in saved["rows"]}
for raw in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if raw.startswith("KAKAO_REST_API_KEY="):
        os.environ["KAKAO_REST_API_KEY"] = raw.split("=", 1)[1].strip().strip('"').strip("'")
os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"
if not os.environ.get("KAKAO_REST_API_KEY"):
    raise SystemExit("Kakao key unavailable; no call made")

report = {"sample": "public Seoul City Hall vicinity to Gangnam Station vicinity",
          "attempted_at": datetime.now(timezone.utc).isoformat(),
          "api_calls": {"kakao_publictraffic": 0, "topis": 0},
          "saved_topis_received_at": saved["received_at"],
          "saved_topis_source_observed_at": None,
          "candidate_count": None, "bus_leg_count": None,
          "identified_count": 0, "mapped_leg_count": 0,
          "mapping_reasons": {}, "candidates": [], "status": "attempted"}
ATTEMPT.write_text(report["attempted_at"], encoding="utf-8")
try:
    # Exactly one live call; KakaoClient has no automatic retries here.
    report["api_calls"]["kakao_publictraffic"] = 1
    result = KakaoClient().query(RouteQuery((37.5663, 126.9779), (37.4979, 127.0276)))
    report["candidate_count"] = len(result.candidates)
    reasons = Counter()
    unique_links = []
    for candidate in result.candidates:
        bus_legs = [leg for leg in candidate["legs"] if leg["mode"] == "bus"]
        if not bus_legs:
            continue
        detail = {"candidate_id": candidate["candidate_id"], "bus_leg_count": len(bus_legs),
                  "bus_distance_m": None, "mapped_link_count": 0,
                  "mapped_interior_distance_m": 0.0,
                  "saved_snapshot_observed_distance_m": 0.0,
                  "saved_snapshot_distance_coverage": None,
                  "fresh_distance_coverage": None, "time_coverage": None, "legs": []}
        distances = [leg.get("distance_m") for leg in bus_legs]
        if all(type(value) in (int, float) and value > 0 for value in distances):
            detail["bus_distance_m"] = round(sum(distances), 2)
        for leg_index, leg in enumerate(bus_legs):
            match = match_bus_leg(leg, bus, by_standard, allow_inferred=True)
            report["bus_leg_count"] = (report["bus_leg_count"] or 0) + 1
            if match.get("identity_source") == "bis_inferred":
                report["identified_count"] += 1
            if match["status"] == "mapped":
                report["mapped_leg_count"] += 1
            reason = match["reason"] or "mapped"
            reasons[reason] += 1
            mapped_distance = saved_distance = 0.0
            for link in match["links"]:
                length = sum(point_distance_m(*a, *b) for a, b in zip(link["path"], link["path"][1:]))
                mapped_distance += length
                if link["service_link_id"] in saved_service_ids:
                    saved_distance += length
                if link["standard_link_id"] not in unique_links:
                    unique_links.append(link["standard_link_id"])
            detail["mapped_link_count"] += len(match["links"])
            detail["mapped_interior_distance_m"] += mapped_distance
            detail["saved_snapshot_observed_distance_m"] += saved_distance
            detail["legs"].append({"leg_index": leg_index, "identity_source": match.get("identity_source"),
                                   "status": match["status"], "reason": match["reason"],
                                   "bus_distance_m": leg.get("distance_m"),
                                   "mapped_link_count": len(match["links"]),
                                   "mapped_interior_distance_m": round(mapped_distance, 2)})
        detail["mapped_interior_distance_m"] = round(detail["mapped_interior_distance_m"], 2)
        detail["saved_snapshot_observed_distance_m"] = round(detail["saved_snapshot_observed_distance_m"], 2)
        if detail["bus_distance_m"] and detail["saved_snapshot_observed_distance_m"] <= detail["bus_distance_m"] * 1.02:
            detail["saved_snapshot_distance_coverage"] = round(
                detail["saved_snapshot_observed_distance_m"] / detail["bus_distance_m"], 4)
        report["candidates"].append(detail)
    report["mapping_reasons"] = dict(reasons)
    report["unique_verified_links"] = len(unique_links)
    report["link_budget_exceeded"] = len(unique_links) > 8
    report["status"] = "complete"
except Exception as error:
    report["status"] = f"failed_{type(error).__name__}"
finally:
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "candidates"}, ensure_ascii=False))
