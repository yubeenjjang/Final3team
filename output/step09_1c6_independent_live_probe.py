"""Two approved independent Kakao samples and at most eight verified TOPIS links.

Never persist provider response bodies, stop arrays, route lines, or API keys.
"""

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
from api.services.topis_boarded_catalog import load_topis_boarded_groups
from api.services.topis_road_catalog import load_topis_links
from api.services.topis_road_collection import TopisRoadCollector


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "output" / "step09_1c6_independent_live_probe_result.json"
ATTEMPT = ROOT / "output" / ".step09_1c6_independent_live_probe_attempted"
if RESULT.exists() or ATTEMPT.exists():
    raise SystemExit("Probe already attempted; duplicate calls refused")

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

samples = (
    ("Gongdeok to Jongno 2-ga, 260 static candidate",
     (37.5445016819, 126.951354443), (37.5701723774, 126.984990259)),
    ("Wedding Town to Cheongnyangni Transfer Center, 270 static candidate",
     (37.557092, 126.951517), (37.5802508767, 127.046077139)),
)
calls = Counter()
report = {"attempted_at": datetime.now(timezone.utc).isoformat(),
          "shared_remaining_unverified_user_waived": True, "automatic_retries": 0,
          "status": "attempted", "samples": [], "api_calls": {},
          "topis": {"status": "not_attempted", "attempted_service_links": 0}}
ATTEMPT.write_text(report["attempted_at"], encoding="utf-8")
all_candidates = []
try:
    for sample_index, (label, origin, destination) in enumerate(samples, 1):
        if calls["kakao_publictraffic"] >= 2:
            break
        item = {"sample": label, "sample_index": sample_index, "status": "attempted",
                "candidate_count": None, "bus_leg_count": 0, "identified_legs": 0,
                "old_mapped_legs": 0, "new_mapped_legs": 0, "identity_reasons": {},
                "unidentified_diagnostics": {}, "old_mapping_reasons": {},
                "new_mapping_reasons": {}, "candidates": []}
        report["samples"].append(item)
        try:
            calls["kakao_publictraffic"] += 1
            result = KakaoClient().query(RouteQuery(origin, destination))
        except Exception as error:
            item["status"] = f"failed_{type(error).__name__}"
            continue
        item["candidate_count"] = len(result.candidates)
        identity_reasons, diagnostics = Counter(), Counter()
        old_reasons, new_reasons = Counter(), Counter()
        for candidate in result.candidates:
            buses = [leg for leg in candidate["legs"] if leg.get("mode") == "bus"]
            if not buses:
                continue
            candidate_id = f"s{sample_index}_{candidate['candidate_id']}"
            # Keep provider route in memory only. Prefix IDs for cross-sample dedup.
            all_candidates.append({**candidate, "candidate_id": candidate_id})
            candidate_row = {"candidate_id": candidate_id, "bus_leg_count": len(buses),
                             "bus_distance_m": sum(leg.get("distance_m") or 0 for leg in buses),
                             "old_mapped_legs": 0, "new_mapped_legs": 0,
                             "leg_reasons": []}
            for leg in buses:
                identity = identify_bus_leg(leg, bus)
                old = match_bus_leg(leg, bus, by_one, allow_inferred=True)
                new = match_bus_leg(leg, bus, by_all, allow_inferred=True,
                                    unmatched_reasons=unmatched)
                item["bus_leg_count"] += 1
                item["identified_legs"] += identity["status"] == "identified"
                item["old_mapped_legs"] += old["status"] == "mapped"
                item["new_mapped_legs"] += new["status"] == "mapped"
                candidate_row["old_mapped_legs"] += old["status"] == "mapped"
                candidate_row["new_mapped_legs"] += new["status"] == "mapped"
                identity_reasons[identity["reason"] or "identified"] += 1
                old_reasons[old["reason"] or "mapped"] += 1
                new_reasons[new["reason"] or "mapped"] += 1
                diagnostic = (diagnose_unmatched_stop_sequence(leg, bus)
                              if identity["reason"] == "stop_sequence_unmatched" else None)
                if diagnostic:
                    diagnostics[diagnostic["category"]] += 1
                candidate_row["leg_reasons"].append({
                    "identity": identity["reason"] or "identified",
                    "diagnostic": diagnostic["category"] if diagnostic else None,
                    "old": old["reason"] or "mapped", "new": new["reason"] or "mapped",
                    "verified_service_links": len(new["links"]),
                    "verified_one_to_many_links": sum(
                        len(link.get("standard_link_ids") or []) > 1 for link in new["links"]),
                })
            item["candidates"].append(candidate_row)
        item.update(status="compared", identity_reasons=dict(identity_reasons),
                    unidentified_diagnostics=dict(diagnostics),
                    old_mapping_reasons=dict(old_reasons), new_mapping_reasons=dict(new_reasons))

    if any(sample["new_mapped_legs"] for sample in report["samples"]):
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
            observed = asyncio.run(collector.collect_boarded(all_candidates, bus))
            report["topis"] = {"status": "completed", "attempted_service_links": calls["topis_traffic_info"],
                               "unique_verified_service_links": observed["unique_verified_links"],
                               "selected_service_links": observed["selected_links"],
                               "budget_exceeded": observed["link_budget_exceeded"],
                               "unavailable_links": observed["unavailable_links"],
                               "candidate_road_observations": [
                                   {key: row.get(key) for key in (
                                       "candidate_id", "bus_distance_m", "observed_distance_m",
                                       "distance_coverage", "bus_duration_min", "time_coverage",
                                       "source_freshness")} for row in observed["candidate_road_observations"]]}
    else:
        report["topis"]["status"] = "no_verified_service_links"
    report["status"] = "complete"
except Exception as error:
    report["status"] = f"failed_{type(error).__name__}"
finally:
    report["api_calls"] = dict(calls)
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "api_calls": report["api_calls"],
                      "samples": [{key: value for key, value in row.items() if key != "candidates"}
                                  for row in report["samples"]],
                      "topis": {key: value for key, value in report["topis"].items()
                                if key != "candidate_road_observations"}}, ensure_ascii=False))
