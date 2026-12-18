"""CityData comparison with offline area and observation fixtures."""

from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from api.providers.route_base import KST
from api.services import route_nearby_crowd as engine
from .test_bus_route_identity import BUS, leg

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


NOW = datetime(2026, 12, 18, 12, tzinfo=KST)


def reading(level, age=5):
    return NS(status="ok", data=NS(congest_level=level, population_min=10, population_max=20,
                                   observed_at=NOW - timedelta(minutes=age)))


def route(code, minutes=20):
    return {"candidate_id": code, "duration_min": minutes, "legs": [leg()]}


@pytest.fixture
def city(monkeypatch):
    state = NS(values={"a": reading("붐빔"), "b": reading("여유")}, calls=[], zones={})

    async def get_area(area):
        state.calls.append(area.code)
        value = state.values.get(area.code)
        if isinstance(value, Exception):
            raise value
        return value

    def mapping(facility, areas):
        key = facility["facility_id"]
        code = state.zones.get(key, key)
        if code is None:
            return (), 0, "competing_areas"
        return (NS(code=code, name=code),), 0, None

    def identify(candidate, *_):
        code = candidate["candidate_id"]
        if code == "unknown":
            return {"status": "facility_unverified", "reason": "missing_line"}
        return {"status": "identified", "facility_id": code, "mode": "subway"}

    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(engine.seoul_crowd, "get_service", lambda: NS(get_area=get_area))
    monkeypatch.setattr(engine.metro_map, "load_catalog", lambda: NS(areas=()))
    monkeypatch.setattr(engine.metro_map, "_map_area", mapping)
    monkeypatch.setattr(engine, "identify_facility", identify)
    return state


async def compare(*routes):
    return await engine.compare_nearby_crowd(list(routes), "return", 37.5, 127, BUS, now=NOW)


async def test_step02_bus_and_fresh_boundary(city, monkeypatch):
    from api.services.route_nearby_facility import identify_facility
    monkeypatch.setattr(engine, "identify_facility", identify_facility)
    second = route("second", 26)
    for field in ("stops", "path"):
        second["legs"][0][field].pop(0)
    city.values["b"] = reading("여유", 45)
    result = await compare(route("first"), second)
    assert result["recommended_candidate_id"] == "second" and result["crowd_advantage"]
    row = result["evaluations"][1]
    assert row["facility"]["facility_id"] == "b" and row["facility"]["role"] == "board"
    assert row["observed_at"] == (NOW - timedelta(minutes=45)).isoformat()
    assert result["source"] == "서울시 실시간 도시데이터"


@pytest.mark.parametrize("value,reason", [
    (None, "api_unavailable"), (TimeoutError(), "api_unavailable"),
    (reading("여유", 45.01), "stale"), (reading("여유", -6), "invalid_observed_at"),
    (reading("모름"), "invalid_level"),
])
async def test_unknown_is_never_quiet(city, value, reason):
    city.values["b"] = value
    result = await compare(route("a"), route("b"))
    assert result["status"] == "insufficient" and result["recommended_candidate_id"] is None
    assert result["evaluations"][1]["reason"] == reason
    assert result["evaluations"][1]["level"] is None


async def test_shared_area(city):
    city.zones["b"] = "a"
    result = await compare(route("a"), route("b"))
    assert result["reason"] == "same_area" and not result["crowd_advantage"]
    assert not city.calls


async def test_level_tie(city):
    city.values["a"] = reading("여유")
    result = await compare(route("a", 21), route("b"))
    assert result["status"] == "tied" and not result["crowd_advantage"]
    assert result["recommended_candidate_id"] == "b"


@pytest.mark.parametrize("base,extra", [(20, 6), (60, 15)])
async def test_detour_from_unverified_fastest(city, base, extra):
    result = await compare(route("unknown", base), route("a", base + extra),
                           route("b", base + extra + 0.01))
    assert result["fastest_min"] == base and result["status"] == "insufficient"
    assert [r["reason"] for r in result["evaluations"]] == [
        "facility_unverified", None, "detour_exceeded"]
    assert not city.calls


async def test_ambiguous_and_partial_failure(city):
    city.zones["x"] = None
    city.values["y"] = TimeoutError()
    result = await compare(*(route(code) for code in "xyab"))
    assert result["recommended_candidate_id"] == "b"
    assert result["evaluations"][0]["reason"] == "competing_areas"
    assert "x" not in city.calls


async def test_cap_and_dedup_shortest_first(city):
    city.zones["duplicate"] = "b"
    result = await compare(route("last", 25), *(route(code) for code in "abcdefgh"), route("duplicate", 22))
    assert city.calls == list("abcdefgh")
    assert result["evaluations"][0]["reason"] == "area_limit"
    assert result["evaluations"][-1]["level"] == "여유"
    assert result["recommended_candidate_id"] == "b"


@pytest.mark.parametrize("routes", [[], [route("a")], [route("a"), route("a")],
                                    [route("a"), route("b", float("nan"))]])
async def test_insufficient(city, routes):
    result = await compare(*routes)
    assert result["status"] == "insufficient" and not city.calls


async def test_mock_provider_no_lookup(city, monkeypatch):
    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: False)
    assert (await compare(route("a"), route("b")))["reason"] == "real_provider_unavailable"
    assert not city.calls


async def test_visit_with_real_mapping_logic_and_fixture_polygons(monkeypatch):
    def area(code):
        y, x = BUS.stop_locations[code]
        ring = [(y + dy * .0001, x + dx * .0001)
                for dy, dx in [(-1, -1), (-1, 1), (1, 1), (1, -1), (-1, -1)]]
        return NS(name=code, code=code, polygons=[[ring]])

    async def get_area(zone):
        return reading("보통" if zone.code == "b" else "약간 붐빔")

    monkeypatch.setattr(engine.metro_map, "load_catalog", lambda: NS(areas=(area("b"), area("c"))))
    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(engine.seoul_crowd, "get_service", lambda: NS(get_area=get_area))
    short_leg = route("to_b", 23)
    for field in ("stops", "path"):
        short_leg["legs"][0][field].pop()
    result = await engine.compare_nearby_crowd([route("to_c"), short_leg], "visit", 37.5, 127, BUS, now=NOW)
    assert result["recommended_candidate_id"] == "to_b"
    assert result["evaluations"][1]["facility"]["role"] == "alight"
    assert result["evaluations"][1]["area_code"] == "b"
