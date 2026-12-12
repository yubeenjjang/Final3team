"""One-shot POST/selected GET probe. Saves aggregates only, never supplier payloads."""
import asyncio
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
OUT = ROOT / "output" / "step09_1d4d1b2_live_probe_result.json"
MARK = ROOT / "output" / ".step09_1d4d1b2_live_probe_attempted"
DRY_RUN = os.environ.get("D1B2_DIAGNOSTIC_NO_HTTP") in ("1", "2")
if DRY_RUN:
    suffix = os.environ["D1B2_DIAGNOSTIC_NO_HTTP"]
    OUT = ROOT / "output" / f"step09_1d4d1b2_offline_diagnostic_{suffix}.json"
    MARK = ROOT / "output" / f".step09_1d4d1b2_offline_diagnostic_{suffix}_attempted"
if OUT.exists() or MARK.exists():
    raise SystemExit("probe already attempted")
for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if line.startswith(("KAKAO_REST_API_KEY=", "DATA_GO_KR_SERVICE_KEY=", "SEOUL_BUS_LOCATION_API_KEY=")):
        name, value = line.split("=", 1)
        os.environ[name] = value.strip().strip('"').strip("'")
for name in ("KAKAO_REST_API_KEY", "DATA_GO_KR_SERVICE_KEY", "SEOUL_BUS_LOCATION_API_KEY"):
    if not os.environ.get(name):
        raise SystemExit(f"{name} not configured; no call")
os.environ.update({
    "ROUTE_PROVIDER": "real", "ROUTE_STORE": "memory", "FESTIVAL_DATA": "mock",
    "AUTH_PROVIDER": "mock", "NOTICES_PROVIDER": "mock", "TRANSIT_PROVIDER": "mock",
    "VISIT_FORECAST_PROVIDER": "mock",
    "BUS_CROWD_PROVIDER": "real", "KAKAO_ACCESS_WALK_ENABLED": "false",
    "UTIC_ENABLED": "false", "ROUTE_TOPIS_ROAD_ENABLED": "false",
    "ROUTE_TMAP_DAILY_LIMIT": "0", "ROUTE_KAKAO_DAILY_LIMIT": "1",
    "SEOUL_BUS_DAILY_LIMIT": "1", "SEOUL_BUS_LOCATION_DAILY_LIMIT": "1",
    "ROUTE_QUOTA_FILE": str(ROOT / "output" / (".step09_1d4d1b2_dry_route_quota.json" if DRY_RUN else ".step09_1d4d1b2_route_quota.json")),
    "FESTIVAL_INFO_QUOTA_FILE": str(ROOT / "output" / (".step09_1d4d1b2_dry_info_quota.json" if DRY_RUN else ".step09_1d4d1b2_info_quota.json")),
})

from fastapi.testclient import TestClient
from api.main import app
from api.providers.kakao import KakaoClient
from api.providers.festival_source import FestivalSource
from api.providers import bus_crowding as bus_provider
from api.providers.route_base import KST, ProviderError
from api.services import real_routes, bus_crowding, route_traffic_context, route_road_context
from api.services.route_crowding import v2_response_summary
from api.services.route_crowding_v2 import evaluate_crowd_v2

calls = Counter()
metrics = {"location_rows": 0, "data_tm_parseable": 0, "location_rows_normalized": 0,
           "fresh_120s": 0, "arrival_vehicle_id_count": 0}
report = {"at_kst": datetime.now(KST).isoformat(), "sample": "public city hall to Gangnam vicinity",
          "mode": "offline_http_blocked" if DRY_RUN else "live",
          "shared_remaining": "unverified_explicitly_approved", "calls": {}, "status": "attempted",
          "post_status": None, "selection_token_issued": False, "candidate_count": 0,
          "bus_candidate_count": 0, "bus_leg_count": 0, "bis_identified_count": 0,
          "bis_failure_reasons": {}, "selected": None, "metrics": metrics}

old_kakao_send = KakaoClient._send
def kakao_send(self, client, method, url, headers, params, body):
    if url.path != "/v2/routing/publictraffic" or calls["kakao_transit"] >= 1:
        raise RuntimeError("unapproved Kakao call blocked")
    calls["kakao_transit"] += 1
    if DRY_RUN:
        raise RuntimeError("diagnostic blocked Kakao HTTP")
    return old_kakao_send(self, client, method, url, headers, params, body)
KakaoClient._send = kakao_send

source = FestivalSource()
old_source_send = source._send
async def source_send(kind, url, params, timeout_s):
    if kind not in ("seoul_bus_arrival", "seoul_bus_location") or calls[kind] >= 1:
        raise RuntimeError("unapproved bus call blocked")
    calls[kind] += 1
    return await old_source_send(kind, url, params, timeout_s)
source._send = source_send
bus_crowding.get_client = lambda: source

old_position_rows = bus_provider._position_rows
def position_rows(root, route_id, fetched_at):
    rows = root.findall(".//itemList")
    metrics["location_rows"] = len(rows)
    for row in rows:
        try:
            bus_provider._source_time(row.findtext("dataTm") or "")
            metrics["data_tm_parseable"] += 1
        except ValueError:
            pass
    snapshot = old_position_rows(root, route_id, fetched_at)
    metrics["location_rows_normalized"] = len(snapshot.vehicles)
    metrics["fresh_120s"] = len(bus_provider.fresh_vehicles(snapshot, source.now()))
    return snapshot
bus_provider._position_rows = position_rows

old_verified = bus_crowding.read_verified_arrivals
async def verified(*args):
    reading = await old_verified(*args)
    metrics["arrival_vehicle_id_count"] = sum(bool(value) for value in reading.vehicle_ids)
    return reading
bus_crowding.read_verified_arrivals = verified

class NoTmap:
    def query(self, _query):
        raise ProviderError("quota", "tmap")

service = real_routes.RealRouteService(tmap=lambda: NoTmap(), kakao=KakaoClient)
real_routes.get_service = lambda: service
async def no_city_data(_self, _record, result):
    comparison = {**evaluate_crowd_v2(result.candidates, [], []), "reason": "live_probe_citydata_disabled"}
    return v2_response_summary(comparison)
real_routes.RealRouteService._collect_crowd_v2 = no_city_data
async def empty_reference(*_args, **_kwargs):
    return {}
route_traffic_context.route_reference_incidents = empty_reference
route_road_context.route_road_observations = empty_reference

MARK.write_text(report["at_kst"], encoding="utf-8")
try:
    with TestClient(app) as client:
        body = {"request_id": "d1b2-public-city-hall-gangnam", "festival_id": "fst_000001",
                "origin": {"type": "place", "lat": 37.5663, "lng": 126.9779},
                "destination": {"type": "place", "lat": 37.4979, "lng": 127.0276}}
        posted = client.post("/api/v1/routes/return", json=body)
        report["post_status"] = posted.status_code
        if posted.status_code >= 400:
            error = posted.json().get("error") or {}
            report["post_error_code"] = error.get("code")
        if posted.status_code == 200 and posted.json().get("provider") == "kakao":
            route = posted.json()
            route_id = route["route_request_id"]
            token = posted.headers.get("X-Route-Access-Token")
            report["selection_token_issued"] = bool(token)
            candidates = route.get("route_candidates") or []
            report["candidate_count"] = len(candidates)
            report["bus_candidate_count"] = sum(any(leg.get("mode") == "bus" for leg in candidate.get("legs") or [])
                                                for candidate in candidates)
            report["bus_leg_count"] = sum(sum(leg.get("mode") == "bus" for leg in candidate.get("legs") or [])
                                          for candidate in candidates)
            entry = service._secondary_selections.get(route_id)
            if entry is not None and entry.identification_task is not None:
                async def wait_identity():
                    await asyncio.wait_for(asyncio.shield(entry.identification_task), timeout=15)
                client.portal.call(wait_identity)
            reasons = Counter()
            eligible = []
            for candidate in candidates:
                identities = entry.bus_legs.get(candidate["candidate_id"], []) if entry else []
                for identity in identities:
                    reasons[identity.get("reason") or "identified"] += 1
                    report["bis_identified_count"] += identity.get("status") == "identified"
                if len(identities) == 1 and identities[0].get("status") == "identified":
                    eligible.append(candidate["candidate_id"])
            report["bis_failure_reasons"] = dict(reasons)
            if token and eligible:
                candidate_id = eligible[0]
                url = f"/api/v1/routes/return/{route_id}"
                selected = client.get(url, params={"candidate_id": candidate_id},
                                      headers={"X-Route-Access-Token": token})
                info = {"get_status": selected.status_code, "route_preserved": False}
                if selected.status_code == 200:
                    response = selected.json()
                    info["route_preserved"] = response.get("route_status") == "ready"
                    chosen = next((c for c in response.get("route_candidates") or []
                                   if c.get("candidate_id") == candidate_id), {})
                    crowd = (chosen.get("mode_evidence") or {}).get("bus_crowding") or {}
                    leg = (crowd.get("legs") or [{}])[0]
                    ref = leg.get("vehicle_reference") or {}
                    info.update(bus_status=crowd.get("status"), leg_status=leg.get("status"),
                                arrival_crowding_count=len(leg.get("arrivals") or []),
                                reference_status=ref.get("status"), scope=ref.get("scope"),
                                observed_vehicle_count=ref.get("observed_vehicle_count"),
                                crowding_vehicle_count=ref.get("crowding_vehicle_count"),
                                distribution=ref.get("distribution", {}),
                                matched_arrival_count=len(ref.get("matched_arrivals") or []),
                                latest_observed_at=ref.get("latest_observed_at"))
                    before = dict(calls)
                    repeated = client.get(url, params={"candidate_id": candidate_id},
                                          headers={"X-Route-Access-Token": token})
                    info["repeat_get_status"] = repeated.status_code
                    info["repeat_used_cache"] = before == dict(calls)
                report["selected"] = info
                report["status"] = "completed" if selected.status_code == 200 else "selected_get_failed"
            else:
                report["status"] = "no_identified_single_bus_candidate" if token else "selection_token_missing"
        else:
            report["status"] = "post_not_sync_kakao"
except Exception as exc:
    report["status"] = "failed"
    report["error_type"] = type(exc).__name__
finally:
    report["calls"] = dict(calls)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
