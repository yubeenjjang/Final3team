import asyncio
import time

import httpx2
import pytest

from api.providers.seoul_citydata import SeoulCityData, CityDataError
from api.services.route_station_population import evaluate_walk_and_station_population
from tests.routes.test_route_crowding_v2_followup import _catalog, _route, STATIONS


def test_cancelled_collection_preserves_geometry():
    diagnostics = {"probe_partial": []}

    async def slow(area):
        await asyncio.sleep(1)

    with pytest.raises(TimeoutError):
        asyncio.run(evaluate_walk_and_station_population([_route(provider="kakao")], slow,
            provider="kakao", catalog=_catalog(), stations=STATIONS, timeout_s=.03, diagnostics=diagnostics))
    row = diagnostics["probe_partial"][0]
    assert row["provided_walk_minutes"] == 8 and row["provided_walk_distance_m"] > 0
    assert row["target_points"] == 2 and row["first_access_walk_missing"] is False
    assert diagnostics["status"] == "timeout"


def test_quota_and_transport(monkeypatch):
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "offline-only")
    timings = []

    class Quota:
        def try_acquire(self, provider):
            time.sleep(.01)
            return True

    async def respond(request):
        await asyncio.sleep(.01)
        return httpx2.Response(503)

    client = SeoulCityData(transport=httpx2.MockTransport(respond), timings=timings)
    with pytest.raises(CityDataError):
        asyncio.run(client.fetch("POI001", Quota()))
    assert len(timings) == 1
    t = timings[0]
    assert t["quota_charged"] - t["quota_started"] >= 8
    assert t["response_received"] - t["dispatch"] >= 8
    assert t["client_started"] <= t["client_ready"] <= t["dispatch"]
    assert "failed" in t and "offline-only" not in str(t)


def test_rank_probe_skips_before_citydata(monkeypatch):
    probe = pytest.importorskip("output.step09_1d19", reason="optional local probe unavailable")
    monkeypatch.setattr(probe, "load_catalog", _catalog)
    report = {}
    routes = [dict(candidate_id=key, duration_min=minutes, transfers=1, legs=[{"mode":"bus"}])
              for key, minutes in [("c1", 16), ("c2", 22)]]
    assert asyncio.run(probe.measure(routes, None, report)) is None
    assert report["eligible"] == ["c1"] and report["external_api_call_count"] == 0
    assert len(report["probe_partial"]) == 2
    assert report["probe_partial"][0]["last_access_walk_missing"]
