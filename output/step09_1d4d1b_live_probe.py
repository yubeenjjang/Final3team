"""One-shot, aggregate-only live bus evidence probe. Never saves provider payloads."""
import asyncio
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from api.providers.kakao import KakaoClient
from api.providers.route_base import RouteQuery, KST
from api.providers.festival_source import FestivalSource
from api.services.bus_route_link_map import load_bus_route_catalog
from api.services.bus_route_identity import identify_bus_leg
from api.services import bus_crowding

OUT = ROOT / "output" / "step09_1d4d1b_live_probe_result.json"
MARK = ROOT / "output" / ".step09_1d4d1b_live_probe_attempted"
if OUT.exists() or MARK.exists():
    raise SystemExit("probe already attempted")
for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if line.startswith(("KAKAO_REST_API_KEY=", "DATA_GO_KR_SERVICE_KEY=", "SEOUL_BUS_LOCATION_API_KEY=")):
        name, value = line.split("=", 1)
        os.environ[name] = value.strip().strip('"').strip("'")
for key in ("KAKAO_REST_API_KEY", "DATA_GO_KR_SERVICE_KEY", "SEOUL_BUS_LOCATION_API_KEY"):
    if not os.environ.get(key):
        raise SystemExit(f"missing {key}; no call")
os.environ.update(BUS_CROWD_PROVIDER="real", KAKAO_ACCESS_WALK_ENABLED="false",
                  FESTIVAL_INFO_QUOTA_FILE=str(ROOT / "output" / ".step09_1d4d1b_local_quota.json"),
                  SEOUL_BUS_DAILY_LIMIT="1", SEOUL_BUS_LOCATION_DAILY_LIMIT="1")

calls = Counter()
report = {"sample": "Seoul City Hall vicinity to Gangnam Station vicinity",
          "at_kst": datetime.now(KST).isoformat(), "shared_remaining": "unverified_user_authorized",
          "api_calls": {}, "status": "attempted", "candidate_count": 0,
          "bus_candidate_count": 0, "bus_leg_count": 0, "bis_identified": 0,
          "identity_reasons": {}, "selected": None}

original_kakao_send = KakaoClient._send
def limited_kakao_send(self, client, method, url, headers, params, body):
    if url.path != "/v2/routing/publictraffic" or calls["kakao_transit"] >= 1:
        raise RuntimeError("unapproved Kakao request blocked")
    calls["kakao_transit"] += 1
    return original_kakao_send(self, client, method, url, headers, params, body)
KakaoClient._send = limited_kakao_send

source = FestivalSource()
original_source_send = source._send
async def limited_source_send(kind, url, params, timeout_s):
    limits = {"seoul_bus_arrival": 1, "seoul_bus_location": 1}
    if kind not in limits or calls[kind] >= limits[kind]:
        raise RuntimeError("unapproved Seoul bus request blocked")
    calls[kind] += 1
    return await original_source_send(kind, url, params, timeout_s)
source._send = limited_source_send
bus_crowding.get_client = lambda: source

async def main():
    MARK.write_text(report["at_kst"], encoding="utf-8")
    try:
        result = KakaoClient().query(RouteQuery((37.5663, 126.9779), (37.4979, 127.0276)))
        report["candidate_count"] = len(result.candidates)
        catalog = load_bus_route_catalog(ROOT / "output" / "road_source")
        reasons = Counter()
        eligible = []
        for candidate in result.candidates:
            legs = [(i, leg) for i, leg in enumerate(candidate.get("legs") or []) if leg.get("mode") == "bus"]
            report["bus_candidate_count"] += bool(legs)
            report["bus_leg_count"] += len(legs)
            identities = []
            for index, leg in legs:
                identity = identify_bus_leg(leg, catalog)
                reasons[identity.get("reason") or "identified"] += 1
                if identity["status"] == "identified":
                    report["bis_identified"] += 1
                    identities.append({"leg_index": index, **identity,
                                       "next_stop_id": identity["stop_ids"][1],
                                       "basis": "inferred_bis"})
            if len(legs) == 1 and len(identities) == 1:
                eligible.append((candidate, identities))
        report["identity_reasons"] = dict(reasons)
        if not eligible:
            report["status"] = "no_single_bus_candidate_identified"
            return
        candidate, identities = eligible[0]
        evidence = await bus_crowding._kakao_evidence(identities)
        leg = evidence["legs"][0]
        ref = leg.get("vehicle_reference") or {}
        report["selected"] = {
            "candidate_ordinal": result.candidates.index(candidate) + 1,
            "bus_leg_count": 1, "bus_status": evidence["status"],
            "arrival_status": leg["status"],
            "arrival_crowding_count": len(leg.get("arrivals") or []),
            "vehicle_reference_status": ref.get("status"),
            "vehicle_reference_scope": ref.get("scope"),
            "observed_vehicle_count": ref.get("observed_vehicle_count"),
            "crowding_vehicle_count": ref.get("crowding_vehicle_count"),
            "distribution": ref.get("distribution", {}),
            "matched_arrival_count": len(ref.get("matched_arrivals") or []),
            "latest_observed_at": ref.get("latest_observed_at"),
            "fetched_at": ref.get("fetched_at"),
        }
        report["status"] = "completed"
    except Exception as exc:
        report["status"] = "failed"
        report["error_type"] = type(exc).__name__
    finally:
        report["api_calls"] = dict(calls)
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))

asyncio.run(main())
