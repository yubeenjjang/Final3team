"""Run full FastAPI request flow with fixed providers and synthetic routes.

No network, database, route provider, or live crowd request is made. The fcntl shim
is test-only because the application quota lock is designed for Linux.
"""

import asyncio
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

if sys.platform == "win32":
    sys.modules.setdefault("fcntl", types.SimpleNamespace(flock=lambda *_: None, LOCK_EX=2))

from fastapi.testclient import TestClient  # noqa: E402

from api.main import app  # noqa: E402
from api.providers.tmap import _candidate  # noqa: E402
from api.routers.routes import routes  # noqa: E402
from api.services import crowd_map, route_crowding  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "backend/tests/routes/fixtures/tmap_seoul_multi.json"
OUT = ROOT / "output/demo_api_integration_20261130.json"
NOW = datetime(2026, 11, 30, 16, 0, tzinfo=timezone(timedelta(hours=9)))
FESTIVAL = "fst_000001"

raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
candidates = [
    parsed[0] if isinstance(parsed, tuple) else parsed
    for index, entry in enumerate(raw["metaData"]["plan"]["itineraries"], 1)
    for parsed in [_candidate(index, entry)]
]


def signal(level):
    return {"status": "available", "match_status": "unique", "level": level,
            "observed_at": NOW.isoformat(), "source": "fixed_integration_test", "is_mock": True}


OBSERVATIONS = {
    ("c1", 0, "population"): signal("붐빔"),
    ("c1", 1, "road_traffic"): signal("정체"),
    ("c1", 1, "bus_onboard"): signal("혼잡"),
    ("c1", 2, "population"): signal("붐빔"),
    ("c2", 0, "population"): signal("여유"),
    ("c2", 2, "population"): signal("여유"),
}


def route_body():
    return {"route_request_id": "rr_DEMO123", "route_status": "ready", "festival_id": FESTIVAL,
            "direction": "return", "route_preference": "less_crowded", "route_candidates": candidates,
            "provider": "tmap", "provider_tier": "primary", "queried_at": NOW.isoformat(),
            "coverage": {"scope": "national", "region_code": "SEOUL", "supported": True},
            "score_version": None, "notices": [], "is_mock": True}


class FixedRouteService:
    return_selection_token = staticmethod(lambda route_id: "test-token")
    live_candidates_for_selection = staticmethod(lambda route_id: candidates)

    async def create_route(self, direction, request, submitted_body):
        return 200, route_body()

    async def get_route_response(self, direction, route_id, token):
        return route_body()


async def fixed_area(area, distance=0.0):
    return SimpleNamespace(status="ok", data=SimpleNamespace(
        observed_at=NOW, congest_level="보통", population_min=100, population_max=200))


def summary(body):
    return {"route_status": body["route_status"],
            "is_mock": body["is_mock"],
            "crowd_comparison_status": body["crowd_comparison_status"],
            "score_version": body["score_version"],
            "candidate_ids": [item["candidate_id"] for item in body["route_candidates"]],
            "candidate_crowd": [{"candidate_id": item["candidate_id"],
                                 "status": item["crowd_evidence"]["status"],
                                 "score": item["crowd_evidence"]["score"],
                                 "coverage": item["crowd_evidence"]["coverage"]}
                                for item in body["route_candidates"]],
            "notices": body["notices"]}


def main():
    fixed_service = FixedRouteService()
    fixed_crowd = SimpleNamespace(get_area=fixed_area)
    with patch.object(routes.real_routes, "uses_real_routes", return_value=True), \
         patch.object(routes.real_routes, "get_service", return_value=fixed_service), \
         patch.object(routes.route_rate_limit, "enforce", return_value=None), \
         patch.object(crowd_map.seoul_crowd, "uses_real_crowd", return_value=True), \
         patch.object(crowd_map.seoul_crowd, "get_service", return_value=fixed_crowd), \
         patch.object(crowd_map, "approved_area_codes", return_value={"POI009"}), \
         patch.object(crowd_map, "needs_human_review", return_value=True), \
         patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock(side_effect=RuntimeError)):
        with TestClient(app) as client:
            festival = client.get(f"/api/v1/festivals/{FESTIVAL}")
            crowd = client.get(f"/api/v1/festivals/{FESTIVAL}/crowd-map")
            stale_data = SimpleNamespace(observed_at=NOW - timedelta(minutes=46),
                                         congest_level="보통", population_min=100, population_max=200)
            with patch.object(fixed_crowd, "get_area", new=AsyncMock(return_value=SimpleNamespace(status="stale", data=stale_data))):
                stale_map = client.get(f"/api/v1/festivals/{FESTIVAL}/crowd-map")
            with patch.object(fixed_crowd, "get_area", new=AsyncMock(return_value=SimpleNamespace(status="unavailable", data=None))):
                unavailable_map = client.get(f"/api/v1/festivals/{FESTIVAL}/crowd-map")
            outside = SimpleNamespace(region_code="BUSAN", lat=35.1, lng=129.0)
            with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=outside)):
                outside_map = client.get(f"/api/v1/festivals/{FESTIVAL}/crowd-map")
            request = {"request_id": "demo-crowd-001", "festival_id": FESTIVAL,
                       "destination": {"lat": 37.56, "lng": 126.99}, "route_preference": "less_crowded"}
            with patch.object(route_crowding, "_observations", new=AsyncMock(return_value=OBSERVATIONS)):
                compared = client.post("/api/v1/routes/return", json=request)
            with patch.object(route_crowding, "_observations", new=AsyncMock(side_effect=TimeoutError)):
                fallback = client.get("/api/v1/routes/return/rr_DEMO123", headers={"X-Route-Access-Token": "test-token"})
    assert all(response.status_code == 200 for response in
               (festival, crowd, stale_map, unavailable_map, outside_map, compared, fallback))
    assert crowd.json()["layers"]["population"]["features"][0]["geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert compared.headers.get("X-Route-Access-Token") == "test-token"
    assert stale_map.json()["layers"]["population"]["status"] == "stale"
    assert unavailable_map.json()["layers"]["population"]["status"] == "unavailable"
    assert outside_map.json()["layers"]["population"]["status"] == "unsupported"
    assert compared.json()["crowd_comparison_status"] == "compared"
    assert [row["candidate_id"] for row in compared.json()["route_candidates"]] == ["c2", "c1", "c3"]
    assert fallback.json()["crowd_comparison_status"] == "insufficient"
    assert [row["candidate_id"] for row in fallback.json()["route_candidates"]] == ["c1", "c2", "c3"]
    result = {"mode": "fixed providers and synthetic route fixture; no external requests",
              "festival": {"http": festival.status_code, "festival_id": FESTIVAL},
              "crowd_map": {"http": crowd.status_code,
                            "population_status": crowd.json()["layers"]["population"]["status"],
                            "population_features": len(crowd.json()["layers"]["population"]["features"]),
                            "metro_status": crowd.json()["layers"]["metro_access"]["status"]},
              "map_states": {"stale": stale_map.json()["layers"]["population"]["status"],
                             "unavailable": unavailable_map.json()["layers"]["population"]["status"],
                             "outside_seoul": outside_map.json()["layers"]["population"]["status"]},
              "route_compared": {"http": compared.status_code, **summary(compared.json())},
              "route_fallback": {"http": fallback.status_code, **summary(fallback.json())}}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"festival_http": festival.status_code, "map_http": crowd.status_code,
                      "compared": result["route_compared"]["candidate_ids"],
                      "fallback": result["route_fallback"]["candidate_ids"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
