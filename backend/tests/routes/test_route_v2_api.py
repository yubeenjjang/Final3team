"""STEP 10 A04/A05 v2 contract with fake route and crowd providers only."""

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from api.providers.route_base import ProviderResult
from api.providers.route_base import make_candidate
from api.services import real_routes, route_crowding, route_nearby_crowd
from api.services.route_decision_budget import remaining_seconds
from tests.routes.test_p9_real_routes import (  # noqa: F401
    _BODY, _RETURN, _TOKEN, _interrupt_nearby_collection, _synthetic_citydata,
    _synthetic_nearby_facilities, routes,
)


def _result(provider, queried_at):
    candidates = []
    for index, duration in ((1, 20), (2, 24)):
        candidates.append(make_candidate(
            index, duration_min=duration, distance_m=3000, walk_m=400,
            transfers=1, fare_krw=1550,
            legs=[{"mode": "walk", "duration_min": 5, "path": [[37.5, 126.99], [37.5, 126.991]]},
                  {"mode": "subway", "duration_min": duration - 5, "line": "1호선",
                   "stops": [{"name": "가역"}, {"name": "나역"}],
                   "path": [[37.5, 126.991], [37.5, 127.01]]}],
            service_running=True, bus_crowding={"status": "unverified", "reason": "test"},
        ))
    return ProviderResult(provider, "primary" if provider == "tmap" else "secondary",
                          queried_at, candidates, [])


def test_a04_sync_success_has_separate_recommendation_and_default_order(routes, monkeypatch):
    tmap, citydata = _setup_nearby(routes, monkeypatch)
    collect = AsyncMock(wraps=route_nearby_crowd.compare_facility_first)
    legacy = AsyncMock(side_effect=AssertionError("legacy v2 collection must not run"))
    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", collect)
    monkeypatch.setattr(route_crowding, "collect_v2_comparison", legacy)
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-sync-01"})
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["route_status"] == "ready" and body["score_version"] is None
    assert {"crowd_comparison_status", "observation_decision", "ranked_comparable_candidate_ids"}.isdisjoint(body)
    decision = body["nearby_crowd_decision"]
    assert decision["status"] == "recommended"
    assert decision["reason"] == "lowest_level_then_duration"
    assert decision["selection_basis"] == "lower_crowd_level" and decision["crowd_advantage"] is True
    assert body["recommended_candidate_id"] == decision["recommended_candidate_id"] == "c2"
    assert decision["evidence_kind"] == "live_area"
    assert [(row["candidate_id"], row["area_code"], row["level"], row["festival_walk_verified"])
            for row in decision["evaluations"]] == [("c1", "SYN1", "붐빔", True), ("c2", "SYN2", "여유", True)]
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1", "c2"]
    assert body["route_recommendations"]["less_crowded"]["candidate_id"] == "c2"
    assert body["route_recommendations"]["fastest"]["candidate_id"] == "c1"
    assert all("crowd_evidence_v2" not in item for item in body["route_candidates"])
    assert decision["diagnostics"]["observed_count"] == 2
    assert decision["diagnostics"]["transit_api_calls"] == decision["diagnostics"]["walk_api_calls"] == 0
    tmap.assert_called_once()
    collect.assert_awaited_once()
    legacy.assert_not_called()
    assert [call.args[0].code for call in citydata.await_args_list] == ["SYN1", "SYN2"]


def _setup_nearby(routes, monkeypatch):
    result = _result("tmap", routes.clock.now.isoformat())
    tmap = Mock(return_value=result)
    monkeypatch.setattr(routes.tmap, "query", tmap)
    _synthetic_nearby_facilities(monkeypatch)
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    citydata = _synthetic_citydata(monkeypatch, level_by_area={"SYN1": "붐빔", "SYN2": "여유"})
    return tmap, citydata


def test_a04_accepted_a05_repeated_poll_does_not_recollect(routes, monkeypatch):
    tmap, citydata = _setup_nearby(routes, monkeypatch)
    collect = AsyncMock(wraps=route_nearby_crowd.compare_facility_first)
    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", collect)

    gate = threading.Event()

    def delayed(query):
        assert gate.wait(5)
        return tmap(query)

    monkeypatch.setattr(routes.tmap, "query", delayed)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.05)
    try:
        accepted = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-async"})
        assert accepted.status_code == 202
    finally:
        gate.set()
    route_id = accepted.json()["route_request_id"]
    routes.finish(route_id)
    url = f"{_RETURN}/{route_id}"
    headers = {_TOKEN: accepted.json()["route_access_token"]}
    first = routes.client.get(url, headers=headers)
    second = routes.client.get(url, headers=headers)
    assert first.status_code == second.status_code == 200
    a, b = first.json(), second.json()
    assert a["route_status"] == b["route_status"] == "ready"
    assert a["route_candidates"] == b["route_candidates"]
    assert [item["candidate_id"] for item in a["route_candidates"]] == ["c1", "c2"]
    assert a["nearby_crowd_decision"] == b["nearby_crowd_decision"]
    assert a["nearby_crowd_decision"]["status"] == "recommended"
    assert a["recommended_candidate_id"] == b["recommended_candidate_id"] == "c2"
    tmap.assert_called_once()
    collect.assert_awaited_once()
    assert [call.args[0].code for call in citydata.await_args_list] == ["SYN1", "SYN2"]


def test_kakao_sync_route_and_short_lived_selected_summary(routes, monkeypatch):
    tmap, citydata = _setup_nearby(routes, monkeypatch)
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    routes.quota.unavailable.add("tmap")
    result = _result("kakao", routes.clock.now.isoformat())
    for candidate in result.candidates:
        candidate["provider_raw"] = "synthetic-provider-original"
        candidate["legs"][1]["stops"][0].update(lat=37.51, lng=127.03, id="synthetic-stop-id")
    kakao = Mock(return_value=result)
    monkeypatch.setattr(routes.kakao, "query", kakao)
    ready = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-kakao"})
    assert ready.status_code == 200
    body = ready.json()
    assert body["provider"] == "kakao" and body["route_status"] == "ready" and body["score_version"] is None
    assert body["nearby_crowd_decision"]["status"] == "recommended"
    assert body["recommended_candidate_id"] == "c2"
    assert "route_access_token" not in body and ready.headers["Cache-Control"] == "private, no-store"
    token = ready.headers[_TOKEN]
    route_id = body["route_request_id"]
    url = f"{_RETURN}/{route_id}"
    headers = {_TOKEN: token}
    params = {"candidate_id": "c1"}
    poll = routes.client.get(url, headers=headers)
    assert poll.status_code == 200 and poll.json()["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert "route_candidates" not in poll.json()
    assert routes.client.get(url, params=params).status_code == 401
    assert routes.client.get(url, params=params, headers={_TOKEN: "wrong"}).status_code == 403

    selected = routes.client.get(url, headers=headers, params=params)
    assert selected.status_code == 200
    assert selected.headers["Cache-Control"] == "private, no-store"
    selected_body = selected.json()
    assert set(selected_body) == {"route_request_id", "route_status", "direction", "provider", "provider_tier",
                                  "is_mock", "route_candidates", "festival_id", "crowd_status", "score_version",
                                  "access_connection_points", "subway_onboard_reference",
                                  "road_traffic_observation", "traffic_incidents_reference"}
    assert selected_body["route_request_id"] == route_id
    assert selected_body["route_status"] == "ready" and selected_body["provider"] == "kakao"
    assert selected_body["crowd_status"] == "expired" and selected_body["score_version"] == "crowd-v2"
    first, second = selected_body["route_candidates"]
    assert (first["candidate_id"], second["candidate_id"]) == ("c1", "c2")
    for candidate in (first, second):
        fields = {"candidate_id", "summary", "duration_min", "distance_m", "walk_m",
                  "transfers", "fare_krw", "service_running", "legs"}
        assert set(candidate) == fields | ({"mode_evidence"} if candidate is first else set())
        assert candidate["legs"] == [
            {"mode": "walk", "duration_min": 5},
            {"mode": "subway", "duration_min": candidate["duration_min"] - 5, "line": "1호선",
             "stops": [{"name": "가역"}, {"name": "나역"}]},
        ]
    assert set(first["mode_evidence"]) == {"bus_crowding", "boarding_info"}
    raw = json.dumps(selected_body)
    for restricted in ('"path"', '"lat"', '"lng"', '"provider_raw"', "synthetic-provider-original",
                       "synthetic-stop-id", token):
        assert restricted not in raw
    assert routes.service.live_candidates_for_selection(route_id) is None
    assert routes.service._records[route_id].request is None

    routes.clock.now += timedelta(seconds=60)
    expired = routes.client.get(url, headers=headers, params=params)
    assert expired.status_code == 410 and expired.json()["error"]["code"] == "ROUTE_RESULT_EXPIRED"
    assert routes.client.get(url, params=params).status_code == 401
    assert routes.client.get(url, params=params, headers={_TOKEN: "wrong"}).status_code == 403
    tmap.assert_not_called()
    kakao.assert_called_once()
    assert [call.args[0].code for call in citydata.await_args_list] == ["SYN1", "SYN2"]


def test_dynamic_budget_subtracts_route_lookup_and_preserves_reserve(routes, monkeypatch):
    tmap, _ = _setup_nearby(routes, monkeypatch)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 1.5)
    original = route_nearby_crowd.compare_facility_first
    timings = []

    async def collect(*args, **kwargs):
        timings.append((asyncio.get_running_loop().time(), remaining_seconds()))
        return await original(*args, **kwargs)

    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", collect)
    for delay in (0, 0.20):
        def query(request):
            time.sleep(delay)
            return tmap(request)

        monkeypatch.setattr(routes.tmap, "query", query)
        response = routes.client.post(_RETURN, json={
            **_BODY, "request_id": f"v2-budget-{delay}", "destination": {"lat": 37.5 + delay, "lng": 126.9},
        })
        assert response.status_code == 200
        assert response.json()["nearby_crowd_decision"]["status"] == "recommended"
        started, remaining = timings[-1]
        record = routes.service._records[response.json()["route_request_id"]]
        assert 0 < remaining < 1.5
        assert record.sync_deadline - (started + remaining) == pytest.approx(0.45, abs=0.025)

    assert tmap.call_count == len(timings) == 2
    assert timings[0][1] - timings[1][1] >= 0.12


def _assert_default_routes_without_crowd_recommendation(body):
    assert body["route_status"] == "ready"
    assert body["nearby_crowd_decision"]["status"] == "insufficient"
    assert body["nearby_crowd_decision"]["recommended_candidate_id"] is None
    assert body["recommended_candidate_id"] is None
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1", "c2"]
    assert body["route_recommendations"]["fastest"]["candidate_id"] == "c1"
    assert body["route_recommendations"]["less_crowded"]["status"] == "insufficient"


def test_no_remaining_budget_returns_insufficient_without_crowd_fetch(routes, monkeypatch):
    from api.providers import kakao_walk

    tmap, citydata = _setup_nearby(routes, monkeypatch)
    collect = AsyncMock(wraps=route_nearby_crowd.compare_facility_first)
    walk = Mock(wraps=kakao_walk.enrich_access_walks)
    kakao = Mock(wraps=routes.kakao.query)
    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", collect)
    monkeypatch.setattr(kakao_walk, "enrich_access_walks", walk)
    monkeypatch.setattr(routes.kakao, "query", kakao)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.40)

    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-no-time"})
    assert response.status_code == 200
    body = response.json()
    _assert_default_routes_without_crowd_recommendation(body)
    decision = body["nearby_crowd_decision"]
    assert decision["reason"] == "insufficient_sync_time"
    assert decision["diagnostics"]["stage"] == "route_budget"
    assert decision["evaluations"] == []
    for dependency in (collect, citydata, walk, kakao):
        dependency.assert_not_called()
    tmap.assert_called_once()


@pytest.mark.parametrize("reason", ["population_area_budget_exceeded", "population_collection_timeout"])
def test_collection_guard_failure_preserves_default_route(routes, monkeypatch, reason):
    tmap, _ = _setup_nearby(routes, monkeypatch)
    if reason == "population_area_budget_exceeded":
        _synthetic_nearby_facilities(monkeypatch, area_count=9)
        citydata = _synthetic_citydata(monkeypatch, level_by_area={})
    else:
        cancelled = _interrupt_nearby_collection(monkeypatch)

    response = routes.client.post(_RETURN, json={**_BODY, "request_id": f"v2-{reason}"})
    assert response.status_code == 200
    body = response.json()
    _assert_default_routes_without_crowd_recommendation(body)
    decision = body["nearby_crowd_decision"]
    if reason == "population_area_budget_exceeded":
        assert decision["reason"] == "insufficient_connected_facilities"
        assert decision["diagnostics"]["facility_count"] == 9
        assert decision["diagnostics"]["mapped_count"] == 8
        assert [call.args[0].code for call in citydata.await_args_list] == [f"SYN{i}" for i in range(1, 9)]
    else:
        assert cancelled.is_set()
        assert decision["reason"] == "nearby_timeout"
        assert decision["evaluations"] == [{"candidate_id": "c1", "reason": "unobserved_facility"}]
        assert '"path"' not in json.dumps(decision)
    assert all(row.get("level") is None for row in decision["evaluations"])
    assert all(candidate["legs"][0]["path"] for candidate in body["route_candidates"])
    tmap.assert_called_once()


def test_tmap_persists_pathless_v2_summary_in_existing_evidence(routes, monkeypatch):
    from api.repositories.route_store import RouteStore

    store = Mock(spec=RouteStore)
    store.request_for_retry.return_value = None
    store.register.return_value = True
    monkeypatch.setattr(routes.service, "_store", store)
    _setup_nearby(routes, monkeypatch)
    for timed_out, request_id in ((False, "v2-evidence-ok"), (True, "v2-evidence-timeout")):
        if timed_out:
            cancelled = _interrupt_nearby_collection(monkeypatch)
        key = f"synthetic private destination {request_id}"
        response = routes.client.post(_RETURN, json={
            **_BODY, "request_id": request_id, "destination": {"query": key},
        })
        assert response.status_code == 200
        body = response.json()
        persisted = store.finish.call_args.kwargs["result"]
        evidence = json.loads(persisted["evidence"])
        candidates = json.loads(persisted["candidates"])
        decision = evidence["nearby_crowd_decision"]
        assert store.finish.call_args.args[0] == body["route_request_id"]
        assert store.finish.call_args.kwargs["status"] == "ready"
        assert decision == body["nearby_crowd_decision"]
        assert evidence["crowd_v2"] is None
        assert '"path"' not in persisted["evidence"]
        assert '"path"' not in persisted["candidates"]
        assert key not in json.dumps(store.register.call_args.args[0], default=str)
        assert key not in persisted["evidence"] and key not in persisted["candidates"]
        assert [item["candidate_id"] for item in candidates] == ["c1", "c2"]
        if timed_out:
            assert cancelled.is_set()
            assert decision["reason"] == "nearby_timeout"
            assert decision["recommended_candidate_id"] is None
            assert decision["evaluations"] == [{"candidate_id": "c1", "reason": "unobserved_facility"}]
        else:
            assert decision["status"] == "recommended"
            assert decision["recommended_candidate_id"] == "c2"
        assert routes.service._db_match_results[body["route_request_id"]].nearby_by_id[
            body["route_request_id"]
        ] == decision
    assert store.finish.call_count == 2
