import asyncio

import pytest

from api.services.route_station_population import evaluate_walk_and_station_population
from tests.routes.test_route_crowding_v2_followup import NOW, STATIONS, _catalog, _reading, _route


def test_reuse_preserves_duration_and_area_budget():
    candidates = [_route("a"), _route("b"), _route("c")]
    candidates[2]["legs"][0]["duration_min"] = 6
    diagnostics = {}
    calls = []

    async def fetch(area):
        calls.append(area.code)
        return _reading(area)

    walk, stations = asyncio.run(evaluate_walk_and_station_population(
        candidates, fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
        now=NOW, diagnostics=diagnostics))
    assert sorted(calls) == ["A", "B"]
    assert diagnostics["stages"]["walk_maps"] == 3
    assert [w["provided_walk_minutes"] for w in walk] == [8, 8, 10]
    assert all(row["deduplicated_count"] == 2 for row in stations)


def test_timeout_preserves_completed_area_without_returning_a_recommendation():
    diagnostics = {}

    async def fetch(area):
        if area.code == "B":
            await asyncio.sleep(5)
        return _reading(area)

    with pytest.raises(TimeoutError):
        asyncio.run(evaluate_walk_and_station_population(
            [_route()], fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
            now=NOW, timeout_s=.1, diagnostics=diagnostics))
    partial = diagnostics["timeout_evidence"]
    assert partial["diagnostic_only"] and list(partial["areas"]) == ["A"]
    assert partial["areas"]["A"]["level"] == "보통"
    assert partial["areas"]["A"]["observed_at"] == NOW.isoformat()
    assert partial["candidates"][0]["station_areas"] == ["A", "B"]
    assert partial["geometry"][0]["provided_walk_minutes"] == 8
    assert "recommended_candidate_id" not in partial
