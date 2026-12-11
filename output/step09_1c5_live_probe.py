"""One approved Kakao query; up to eight verified TOPIS links, no retries or raw routes."""

import asyncio
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx2

from api.providers.kakao import KakaoClient
from api.providers.route_base import RouteQuery
from api.providers.seoul_road_traffic import _BASE_URL as TOPIS_BASE
from api.providers.tourapi import _KeyRedactor
from api.services.bus_route_identity import diagnose_unmatched_stop_sequence, identify_bus_leg
from api.services.bus_route_link_map import load_bus_route_catalog, match_bus_leg
from api.services.seoul_areas import point_distance_m
from api.services.topis_boarded_catalog import load_topis_boarded_groups
from api.services.topis_road_catalog import load_topis_links
from api.services.topis_road_collection import TopisRoadCollector


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "output" / "step09_1c5_live_probe_result.json"
ATTEMPT = ROOT / "output" / ".step09_1c5_live_probe_attempted"
if RESULT.exists() or ATTEMPT.exists():
    raise SystemExit("Live probe already attempted; duplicate call refused")

folder = ROOT / "output" / "road_source"
paths = [folder / name for name in ("service_links.csv", "standard_links.csv", "service_link_vertices.csv")]
one = load_topis_links(*paths)
groups, unmatched = load_topis_boarded_groups(*paths, one)
bus = load_bus_route_catalog(folder)
by_one = {item["standard_link_id"]: item for item in one}
by_all = {**by_one, **{item["observation_key"]: item for item in groups}}
for raw in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if raw.startswith(("KAKAO_REST_API_KEY=", "SEOUL_OPEN_API_KEY=")):
        name, value = raw.split("=", 1)
        os.environ[name] = value.strip().strip('"').strip("'")
os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"
if not os.environ.get("KAKAO_REST_API_KEY"):
    raise SystemExit("Kakao key unavailable; no call made")

calls = Counter()
report = {"sample": "public Seoul City Hall vicinity to Gangnam Station vicinity",
          "attempted_at": datetime.now(timezone.utc).isoformat(),
          "shared_remaining_unverified_user_waived": True,
          "automatic_retries": 0, "api_calls": {}, "status": "attempted",
          "candidate_count": None, "bus_leg_count": None, "candidates": [],
          "identity_reasons": {}, "unidentified_diagnostics": {},
          "old_mapping_reasons": {}, "new_mapping_reasons": {},
          "topis": {"attempted_service_links": 0, "candidate_road_observations": [],
                    "source_measurement_freshness": "unverified"}}
ATTEMPT.write_text(report["attempted_at"], encoding="utf-8")
try:
    calls["kakao_publictraffic"] += 1
    result = KakaoClient().query(RouteQuery((37.5663, 126.9779), (37.4979, 127.0276)))
    report["candidate_count"] = len(result.candidates)
    identity_reasons = Counter()
    old_reasons = Counter()
    new_reasons = Counter()
    diagnostic_reasons = Counter()
    bus_count = 0
    for candidate in result.candidates:
        buses = [leg for leg in candidate["legs"] if leg.get("mode") == "bus"]
        if not buses:
            continue
        item = {"candidate_id": candidate["candidate_id"], "bus_leg_count": len(buses),
                "old_mapped_legs": 0, "new_mapped_legs": 0,
                "verified_service_links": 0, "verified_interior_distance_m": 0.0,
                "legs": []}
        for index, leg in enumerate(buses):
            bus_count += 1
            identity = identify_bus_leg(leg, bus)
            old = match_bus_leg(leg, bus, by_one, allow_inferred=True)
            new = match_bus_leg(leg, bus, by_all, allow_inferred=True,
                                unmatched_reasons=unmatched)
            identity_reasons[identity["reason"] or "identified"] += 1
            old_reasons[old["reason"] or "mapped"] += 1
            new_reasons[new["reason"] or "mapped"] += 1
            diagnostic = None
            if identity["reason"] == "stop_sequence_unmatched":
                diagnostic = diagnose_unmatched_stop_sequence(leg, bus)
                diagnostic_reasons[diagnostic["category"]] += 1
            item["old_mapped_legs"] += old["status"] == "mapped"
            item["new_mapped_legs"] += new["status"] == "mapped"
            item["verified_service_links"] += len(new["links"])
            length = sum(point_distance_m(*a, *b) for link in new["links"]
                         for a, b in zip(link["path"], link["path"][1:]))
            item["verified_interior_distance_m"] += length
            item["legs"].append({"leg_index": index, "provider_stop_count": len(leg.get("stops") or []),
                                 "provider_bus_distance_m": leg.get("distance_m"),
                                 "identity_status": identity["status"],
                                 "identity_reason": identity["reason"],
                                 "bis_route_id": identity["route_id"],
                                 "unidentified_diagnostic": diagnostic,
                                 "old_status": old["status"], "old_reason": old["reason"],
                                 "new_status": new["status"], "new_reason": new["reason"],
                                 "new_service_links": len(new["links"]),
                                 "new_group_links": sum(len(link.get("standard_link_ids") or []) > 1
                                                        for link in new["links"])})
        item["verified_interior_distance_m"] = round(item["verified_interior_distance_m"], 2)
        report["candidates"].append(item)
    report["bus_leg_count"] = bus_count
    report["identity_reasons"] = dict(identity_reasons)
    report["unidentified_diagnostics"] = dict(diagnostic_reasons)
    report["old_mapping_reasons"] = dict(old_reasons)
    report["new_mapping_reasons"] = dict(new_reasons)
    report["status"] = "kakao_compared"

    if any(item["new_mapped_legs"] for item in report["candidates"]):
        key = os.environ.get("SEOUL_OPEN_API_KEY")
        if not key:
            report["topis"]["status"] = "key_unavailable"
        else:
            encoded = quote(key, safe="")
            redactor = _KeyRedactor(key, encoded)

            async def fetch(service_id):
                if calls["topis_traffic_info"] >= 8 or not service_id.isdecimal() or len(service_id) > 12:
                    raise ValueError("TOPIS call ceiling or service ID validation failed")
                calls["topis_traffic_info"] += 1
                url = TOPIS_BASE.copy_with(path=f"/{encoded}/xml/TrafficInfo/1/1/{service_id}")
                with redactor.protect_logs():
                    async with httpx2.AsyncClient(trust_env=False, timeout=3.0) as client:
                        response = await client.get(url, follow_redirects=False)
                if response.status_code != 200 or len(response.content) > 200_000:
                    raise ValueError("invalid TOPIS response")
                return response.content

            collector = TopisRoadCollector(one, fetch, lambda: calls["topis_traffic_info"] < 8,
                                           boarded_groups=groups, unmatched_reasons=unmatched)
            observed = asyncio.run(collector.collect_boarded(result.candidates, bus))
            report["topis"] = {
                "status": "completed", "attempted_service_links": calls["topis_traffic_info"],
                "unique_verified_service_links": observed["unique_verified_links"],
                "selected_service_links": observed["selected_links"],
                "budget_exceeded": observed["link_budget_exceeded"],
                "unavailable_links": observed["unavailable_links"],
                "source_measurement_freshness": "unverified",
                "candidate_road_observations": [
                    {"candidate_id": row["candidate_id"], "bus_distance_m": row["bus_distance_m"],
                     "observed_distance_m": row["observed_distance_m"],
                     "distance_coverage": row["distance_coverage"],
                     "bus_duration_min": row["bus_duration_min"],
                     "time_coverage": row["time_coverage"],
                     "source_freshness": row["source_freshness"],
                     "legs": [{"status": leg["status"], "reason": leg["reason"],
                               "observed_distance_m": leg["observed_distance_m"],
                               "links": [{"service_link_id": link["service_link_id"],
                                          "standard_link_ids": link["standard_link_ids"],
                                          "speed_kmh": link["speed_kmh"],
                                          "received_at": link["received_at"],
                                          "source_observed_at": link["source_observed_at"]}
                                         for link in leg["links"]]} for leg in row["legs"]]}
                    for row in observed["candidate_road_observations"]]}
    else:
        report["topis"]["status"] = "no_verified_service_links"
    report["status"] = "complete"
except Exception as error:
    report["status"] = f"failed_{type(error).__name__}"
finally:
    report["api_calls"] = dict(calls)
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items()
                      if key not in ("candidates", "topis")}, ensure_ascii=False))
    print(json.dumps({key: value for key, value in report["topis"].items()
                      if key != "candidate_road_observations"}, ensure_ascii=False))
