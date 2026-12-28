"""STEP 06-A offline provider-bound facility routing checks."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from api.providers.route_base import RouteQuery
from api.services import real_routes, route_nearby_crowd as engine
from .test_route_nearby_facility_first import FESTIVAL, HOME, NOW, candidate, observed


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_walk_is_reserved_for_observed_identified_candidates(observed, monkeypatch):
    bad = candidate("bad", 37.503, 19, walk=False)
    good = candidate("b", 37.502, 22, walk=False)
    calls = []
    original_identify = engine.identify_facility
    def identify(route, *args):
        if route["candidate_id"] == "bad":
            return {"status": "facility_unverified", "reason": "missing_line"}
        return original_identify(route, *args)
    monkeypatch.setattr(engine, "identify_facility", identify)
    async def enrich(rows):
        calls.extend(row["candidate_id"] for row in rows)
    result = await engine.compare_facility_first(
        [bad, good], "return", *FESTIVAL, now=NOW, other_endpoint=HOME,
        walk_enricher=enrich)
    assert calls == ["b"]
    assert result["diagnostics"]["walk_targets"][0]["candidate_id"] == "b"
    assert result["evaluations"][0]["reason"] == "facility_unverified"


@pytest.mark.anyio
@pytest.mark.parametrize("direction", ["visit", "return"])
@pytest.mark.parametrize("outcome", ["connected", "wrong_stop", "quota"])
@pytest.mark.parametrize("transit_provider", ["tmap", "kakao"])
async def test_extra_route_requires_actual_target_stop(observed, monkeypatch, outcome, direction, transit_provider):
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    monkeypatch.setenv("KAKAO_ACCESS_WALK_ENABLED", "true")
    monkeypatch.setattr(real_routes, "_bus_catalog_if_available", lambda: None)
    from api.providers import kakao_walk
    from api.services import route_nearby_facility
    monkeypatch.setattr(route_nearby_facility, "identify_facility", engine.identify_facility)
    def walk_result(body, start, end):
        return {"mode": "walk", "duration_min": 2,
                "distance_m": 120, "path": [list(start), list(end)],
                "source": "kakao_walk"}, None
    monkeypatch.setattr(kakao_walk, "_walk_leg_result", walk_result)
    class FakeKakao:
        def _get(self, path, params):
            assert path == "/v2/routing/walk"
            return {"status": "OK"}
    monkeypatch.setattr(real_routes, "KakaoClient", FakeKakao)
    provider = FakeKakao()
    wrong_stop = outcome == "wrong_stop"
    quota_calls = []
    class Quota:
        def try_acquire(self, name):
            quota_calls.append(name)
            return outcome != "quota" or name != transit_provider
    def route(code, lat, minutes=20, walk=True):
        if direction == "return":
            return candidate(code, lat, minutes, walk)
        legs = [{"mode": "subway", "duration_min": minutes-2,
                 "path": [list(HOME), [lat, 127.0]]}]
        if walk:
            legs.append({"mode": "walk", "duration_min": 2,
                         "path": [[lat, 127.0], list(FESTIVAL)]})
        return {"candidate_id": code, "duration_min": minutes, "legs": legs}

    transit_calls = []
    def lookup(query):
        transit_calls.append(query)
        target = "a" if wrong_stop else "b"
        return NS(candidates=[route(target, 37.501 if wrong_stop else 37.502,
                                    22, walk=False)])

    provider.query = lookup
    service = NS(_kakao=lambda: provider, _tmap=lambda: provider, _quota=Quota(),
                 _observe_route_query=lambda integration, lookup, query: lookup(query))
    service._query_provider = lambda *args: real_routes.RealRouteService._query_provider(service, *args)
    source = NS(provider=transit_provider, candidates=[route("a", 37.501)])
    async def run():
        loop = asyncio.get_running_loop()
        record = NS(run_id=None, festival=NS(region_code="SEOUL", lat=FESTIVAL[0], lng=FESTIVAL[1]),
                    accepted=False, deadline=loop.time()+7, sync_deadline=loop.time()+6,
                    direction=direction)
        query = RouteQuery(FESTIVAL, HOME, festival_side="first", defer_festival_walk=True) if direction == "return" else RouteQuery(HOME, FESTIVAL, festival_side="last", defer_festival_walk=True)
        return await real_routes._nearby_decision(record, source, asyncio.Semaphore(1), query, service)
    result = await run()
    if outcome == "quota":
        assert not transit_calls
        assert source.candidates[0]["candidate_id"] == "a"
        assert result["status"] == "insufficient"
        assert result["diagnostics"]["supplement_attempts"][0]["reason"] == "transit_quota"
        assert quota_calls == [transit_provider]
        return

    assert 1 <= len(transit_calls) <= 2
    assert quota_calls.count(transit_provider) == len(transit_calls)
    assert quota_calls.count("kakao_walk") <= 2
    assert transit_calls[0].origin == ((37.502, 127.0) if direction == "return" else HOME)
    assert transit_calls[0].destination == (HOME if direction == "return" else (37.502, 127.0))
    assert len(source.candidates) == (1 if wrong_stop else 2), result
    if wrong_stop:
        assert result["status"] == "insufficient"
        assert result["diagnostics"]["supplement_attempts"][0]["reason"] == "target_facility_mismatch"
    else:
        assert result["status"] == "recommended"
        assert result["recommended_candidate_id"] == "c1"
        assert result["diagnostics"]["supplement_attempts"][0]["reason"] == "connected"
        assert quota_calls == [transit_provider, "kakao_walk"]

def test_step06_d_supplement_targets_diversify_same_grade():
    selected = {
        ("bus", "near"): ({"distance_m": 100}, None, 0),
        ("bus", "next"): ({"distance_m": 120}, None, 0),
        ("subway", "metro"): ({"distance_m": 500}, None, 0),
    }
    observed = {key: (None, {"level": "보통"}) for key in selected}
    targets = real_routes._diverse_supplement_targets(selected, observed, set())
    assert [key for key, _ in targets] == [("bus", "near"), ("subway", "metro")]


def test_step06_d_crowd_grade_precedes_mode_diversity():
    selected = {
        ("bus", "quiet"): ({"distance_m": 200}, None, 0),
        ("bus", "normal"): ({"distance_m": 100}, None, 0),
        ("subway", "normal"): ({"distance_m": 150}, None, 0),
    }
    observed = {
        ("bus", "quiet"): (None, {"level": "여유"}),
        ("bus", "normal"): (None, {"level": "보통"}),
        ("subway", "normal"): (None, {"level": "보통"}),
    }
    targets = real_routes._diverse_supplement_targets(selected, observed, set())
    assert [key for key, _ in targets] == [("bus", "quiet"), ("subway", "normal")]
    assert len(targets) == 2

@pytest.mark.anyio
async def test_step06_e_walk_targets_distinct_facilities_and_areas(observed, monkeypatch):
    original = engine.identify_facility
    def identify(route, *args):
        probe = dict(route, candidate_id="a" if route["candidate_id"].startswith("a") else "b")
        return original(probe, *args)
    monkeypatch.setattr(engine, "identify_facility", identify)
    chosen = []
    async def enrich(rows):
        chosen.extend(row["candidate_id"] for row in rows)
    result = await engine.compare_facility_first(
        [candidate("a1", 37.501, 20, walk=False),
         candidate("a2", 37.501, 21, walk=False),
         candidate("b1", 37.502, 22, walk=False)],
        "return", *FESTIVAL, now=NOW, other_endpoint=HOME, walk_enricher=enrich)
    # The two primary targets run first; a2 can reuse a1's exact endpoint pair.
    assert chosen == ["b1", "a1", "a2"]
    assert [x["candidate_id"] for x in result["diagnostics"]["walk_targets"]] == ["b1", "a1"]
    assert [x["area_code"] for x in result["diagnostics"]["walk_targets"]] == ["b", "a"]
    assert result["evaluations"][1]["reason"] == "festival_walk_unverified"


@pytest.mark.anyio
async def test_step06_e_walk_failure_keeps_exact_reason_and_one_attempt(observed, monkeypatch):
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    monkeypatch.setattr(real_routes, "_bus_catalog_if_available", lambda: None)
    from api.providers import kakao_walk
    from api.services import route_nearby_facility
    monkeypatch.setattr(route_nearby_facility, "identify_facility", engine.identify_facility)
    monkeypatch.setattr(kakao_walk, "_walk_leg_result",
                        lambda body, start, end: (None, "end_mismatch"))
    class FakeKakao:
        def _get(self, path, params):
            return {"status": "OK"}
    monkeypatch.setattr(real_routes, "KakaoClient", FakeKakao)
    calls = []
    class Quota:
        def try_acquire(self, name):
            calls.append(name)
            return True
    def query_provider(name, query, deadline, clock):
        return NS(candidates=[candidate("b", 37.502, 22, walk=False),
                              candidate("b", 37.502, 23, walk=False)])
    service = NS(_kakao=FakeKakao, _quota=Quota(), _query_provider=query_provider)
    source = NS(provider="kakao", candidates=[candidate("a", 37.501)])
    loop = asyncio.get_running_loop()
    record = NS(run_id=None, festival=NS(region_code="SEOUL", lat=FESTIVAL[0], lng=FESTIVAL[1]),
                accepted=False, deadline=loop.time()+7, sync_deadline=loop.time()+6,
                direction="return")
    query = RouteQuery(FESTIVAL, HOME, festival_side="first", defer_festival_walk=True)
    result = await real_routes._nearby_decision(record, source, asyncio.Semaphore(1), query, service)
    attempt = result["diagnostics"]["supplement_attempts"][0]
    assert attempt["facility_match_count"] == 1
    assert attempt["walk_attempts"] == 1
    assert attempt["reason"] == "end_mismatch"
    assert attempt["candidate_diagnostics"][0]["reason"] == "end_mismatch"
    assert calls == ["kakao_walk"]

@pytest.mark.anyio
async def test_step06_e_two_distinct_walks_make_recommendation(observed):
    routes = [candidate("a", 37.501, 20, walk=False),
              candidate("b", 37.502, 22, walk=False)]
    async def enrich(rows):
        for route in rows:
            stop_lat = 37.501 if route["candidate_id"] == "a" else 37.502
            route["legs"].insert(0, {"mode": "walk", "duration_min": 2,
                                     "path": [list(FESTIVAL), [stop_lat, 127.0]]})
    result = await engine.compare_facility_first(
        routes, "return", *FESTIVAL, now=NOW, other_endpoint=HOME,
        walk_enricher=enrich)
    assert result["status"] == "recommended"
    assert result["recommended_candidate_id"] == "b"
    assert result["selection_basis"] == "lower_crowd_level"
    assert {row["facility"]["facility_id"] for row in result["evaluations"]} == {"a", "b"}
