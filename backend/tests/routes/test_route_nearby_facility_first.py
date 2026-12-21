"""Offline facility-first recommendation and complete-route checks."""
import asyncio
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from api.providers.route_base import KST
from api.services import route_nearby_crowd as engine
from api.services.route_nearby_facility import has_verified_festival_walk

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 18, 12, tzinfo=KST)
FESTIVAL = (37.5, 127.0)
HOME = (37.51, 127.01)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def candidate(code, stop_lat, minutes=20, walk=True):
    legs = []
    if walk:
        legs.append({"mode": "walk", "duration_min": 2,
                     "path": [list(FESTIVAL), [stop_lat, 127.0]]})
    legs.append({"mode": "subway", "duration_min": minutes - 2,
                 "path": [[stop_lat, 127.0], list(HOME)]})
    return {"candidate_id": code, "duration_min": minutes, "legs": legs}


@pytest.fixture
def observed(monkeypatch):
    facilities = [{"station_id": "a", "facility_id": "a", "name": "A", "lat": 37.501,
                   "lng": 127.0},
                  {"station_id": "b", "facility_id": "b", "name": "B", "lat": 37.502,
                   "lng": 127.0}]
    calls = []
    monkeypatch.setattr(engine, "nearby_facilities", lambda *_: {"subway": facilities, "bus": []})
    monkeypatch.setattr(engine.metro_map, "load_catalog", lambda: NS(areas=()))
    monkeypatch.setattr(engine.metro_map, "_map_area", lambda point, _: (
        (NS(code="a" if point["lat"] == 37.501 else "b", name="zone"),), 0, None))
    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: True)

    async def get_area(area):
        calls.append(("area", area.code))
        return NS(code=area.code)

    monkeypatch.setattr(engine.seoul_crowd, "get_service", lambda: NS(get_area=get_area))
    monkeypatch.setattr(engine.metro_map, "_resolved_area", lambda area, distance, reading, now: {
        "level": "붐빔" if area.code == "a" else "여유", "observed_at": NOW.isoformat(),
        "last_success_used": False, "latest_fetch_failed": False})

    def identify(route, trip, *_):
        calls.append(("route", route["candidate_id"]))
        code = route["candidate_id"]
        facility = facilities[0] if code == "a" else facilities[1]
        return {**facility, "status": "identified", "mode": "subway", "role": "board"}

    monkeypatch.setattr(engine, "identify_facility", identify)
    return calls


async def test_observe_facilities_before_existing_route_match(observed):
    routes = [candidate("a", 37.501), candidate("b", 37.502, 22)]
    result = await engine.compare_facility_first(routes, "return", *FESTIVAL,
                                                 now=NOW, other_endpoint=HOME)
    assert result["status"] == "recommended" and result["recommended_candidate_id"] == "b"
    assert observed[:2] == [("area", "a"), ("area", "b")]
    assert result["evaluations"][1]["facility"]["role"] == "board"
    assert all(result["timing_ms"][stage] >= 0 for stage in ("discovery", "mapping", "citydata", "connection", "total"))
    assert routes[0]["candidate_id"] == "a"


async def test_missing_festival_walk_withholds_route(observed):
    routes = [candidate("a", 37.501, walk=False), candidate("b", 37.502)]
    result = await engine.compare_facility_first(routes, "return", *FESTIVAL,
                                                 now=NOW, other_endpoint=HOME)
    # STEP 09: candidate 'a' without festival walk is rejected, while officially quiet 'b' qualifies solo.
    assert result["evaluations"][0]["reason"] == "festival_walk_unverified"
    assert result["status"] == "recommended"
    assert result["reason"] == "solo_quiet_official"
    assert result["recommended_candidate_id"] == "b"


def test_disconnected_or_wrong_home_rejected():
    facility = {"lat": 37.501, "lng": 127.0}
    route = candidate("a", 37.501)
    assert has_verified_festival_walk(route, "return", *FESTIVAL, facility, HOME)
    assert not has_verified_festival_walk(route, "return", *FESTIVAL, facility, (37.6, 127.0))
    route["legs"][1]["path"][0] = [37.6, 127.0]
    assert not has_verified_festival_walk(route, "return", *FESTIVAL, facility, HOME)

async def test_equal_level_uses_total_duration(observed, monkeypatch):
    monkeypatch.setattr(engine.metro_map, "_resolved_area", lambda area, distance, reading, now: {
        "level": "보통", "observed_at": NOW.isoformat(),
        "last_success_used": False, "latest_fetch_failed": False})
    routes = [candidate("a", 37.501, 24), candidate("b", 37.502, 20)]
    result = await engine.compare_facility_first(routes, "return", *FESTIVAL,
                                                 now=NOW, other_endpoint=HOME)
    assert result["status"] == "recommended" and result["recommended_candidate_id"] == "b"
    assert result["reason"] == "same_level_shorter_route"
    assert result["crowd_advantage"] is False

async def test_timeout_retains_completed_stage_diagnostics(observed, monkeypatch):
    async def slow_get_area(area):
        await asyncio.sleep(1)
    monkeypatch.setattr(engine.seoul_crowd, "get_service", lambda: NS(get_area=slow_get_area))
    progress = {}
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await engine.compare_facility_first(
                [candidate("a", 37.501), candidate("b", 37.502)],
                "return", *FESTIVAL, now=NOW, other_endpoint=HOME,
                offload_mapping=True, diagnostics=progress)
    assert progress["stage"] == "citydata"
    assert progress["candidate_count"] == 2
    assert progress["facility_count"] == 2
    assert progress["mapped_count"] == 2
    assert progress["area_count"] == 2
    assert all(progress["timing_ms"][key] >= 0 for key in ("discovery", "mapping", "citydata"))


async def test_discovery_offloaded_without_changing_decision(observed, monkeypatch):
    original = engine.nearby_facilities
    def slow_discovery(*args):
        import time
        time.sleep(0.05)
        return original(*args)
    monkeypatch.setattr(engine, "nearby_facilities", slow_discovery)
    ticking = asyncio.create_task(asyncio.sleep(0.01))
    result = await engine.compare_facility_first(
        [candidate("a", 37.501), candidate("b", 37.502, 22)],
        "return", *FESTIVAL, now=NOW, other_endpoint=HOME, offload_mapping=True)
    assert ticking.done()
    assert result["recommended_candidate_id"] == "b"
