"""STEP 10 A04/A05 v2 contract with fake route and crowd providers only."""

import asyncio
import json
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from api.providers.route_base import ProviderResult
from api.providers.route_base import make_candidate
from api.services import real_routes, route_crowding, route_comparison
from api.services.route_crowding_v2 import evaluate_crowd_v2
from tests.routes.test_p9_real_routes import _BODY, _RETURN, _TOKEN, routes  # noqa: F401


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


def _mock_comparison(candidates):
    walks = [{"candidate_id": code, "status": "available", "p_partial_score": score,
              "time_coverage": 0.8, "distance_coverage": 0.8}
             for code, score in (("c1", 80), ("c2", 20))]
    stations = [{"candidate_id": code, "status": "available", "s_partial_score": score,
                 "population_observation_rate": 0.8, "scored_point_count": 2}
                for code, score in (("c1", 80), ("c2", 20))]
    return {**evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic"),
            "observation_decision": {
                "scope": "observed_segments", "candidate_id": "c2",
                "eligible_ids": ["c1", "c2"],
                "costs": {c["candidate_id"]: {"within_detour": True} for c in candidates},
                "signals": {}, "pairs": [], "message": "관측 구간 혼잡 우위",
            },
            "collection_diagnostics": {"area_lookup_count": 2, "cache_hit_count": 1,
                                       "external_api_call_count": 0}}


def _setup(routes, monkeypatch):
    route_calls = []
    crowd_calls = []
    def query(query):
        route_calls.append(query)
        return _result("tmap", routes.clock.now.isoformat())
    async def crowd(candidates, *, provider, timeout_s, decision_deadline=None):
        crowd_calls.append((provider, timeout_s))
        return _mock_comparison(candidates)
    def forbidden(*_args, **_kwargs):
        raise AssertionError("v1 crowd collection must not run")
    monkeypatch.setattr(routes.tmap, "query", query)
    monkeypatch.setattr(route_crowding, "collect_v2_comparison", crowd)
    monkeypatch.setattr(route_crowding, "enrich_route_response", forbidden)
    monkeypatch.setattr(route_comparison, "enrich_route_response", forbidden)
    return route_calls, crowd_calls


def test_a04_sync_success_has_separate_recommendation_and_default_order(routes, monkeypatch):
    route_calls, crowd_calls = _setup(routes, monkeypatch)
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-sync-01"})
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["score_version"] == "crowd-v2"
    assert body["crowd_comparison_status"] == "compared"
    assert body["recommended_candidate_id"] == "c2"
    assert body["observation_decision"]["scope"] == "observed_segments"
    assert body["ranked_comparable_candidate_ids"] == []
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1", "c2"]
    assert body["route_recommendations"]["less_crowded"]["candidate_id"] == "c2"
    assert body["route_recommendations"]["fastest"]["candidate_id"] == "c1"
    assert body["route_candidates"][0]["crowd_evidence_v2"]["score"] is None
    assert body["route_candidates"][0]["crowd_evidence_v2"]["signals"]["R"]["included_in_score"] is False
    assert len(route_calls) == len(crowd_calls) == 1
    assert body["crowd_collection_diagnostics"]["external_api_call_count"] == 0


def test_a04_accepted_a05_repeated_poll_does_not_recollect(routes, monkeypatch):
    route_calls, crowd_calls = _setup(routes, monkeypatch)
    gate = threading.Event()
    original = routes.tmap.query
    def delayed(query):
        assert gate.wait(5)
        return original(query)
    monkeypatch.setattr(routes.tmap, "query", delayed)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.05)
    accepted = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-async"})
    assert accepted.status_code == 202
    gate.set()
    routes.finish(accepted.json()["route_request_id"])
    url = f"{_RETURN}/{accepted.json()['route_request_id']}"
    headers = {_TOKEN: accepted.json()["route_access_token"]}
    first = routes.client.get(url, headers=headers)
    second = routes.client.get(url, headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["crowd_comparison_status"] == second.json()["crowd_comparison_status"] == "compared"
    assert first.json()["recommended_candidate_id"] == second.json()["recommended_candidate_id"] == "c2"
    assert len(route_calls) == len(crowd_calls) == 1


def test_kakao_sync_route_and_short_lived_selected_summary(routes, monkeypatch):
    _route_calls, crowd_calls = _setup(routes, monkeypatch)
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    routes.quota.unavailable.add("tmap")
    kakao_calls = []
    def kakao(query):
        kakao_calls.append(query)
        return _result("kakao", routes.clock.now.isoformat())
    monkeypatch.setattr(routes.kakao, "query", kakao)
    ready = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-kakao"})
    assert ready.status_code == 200
    body = ready.json()
    assert body["provider"] == "kakao" and body["score_version"] == "crowd-v2"
    assert ready.headers["X-Route-Access-Token"]
    selected = routes.client.get(f"{_RETURN}/{body['route_request_id']}",
                                 headers={_TOKEN: ready.headers["X-Route-Access-Token"]},
                                 params={"candidate_id": "c1"})
    assert selected.status_code == 200
    assert selected.json()["route_candidates"][0]["candidate_id"] == "c1"
    assert routes.service.live_candidates_for_selection(body["route_request_id"]) is None
    assert routes.service._records[body["route_request_id"]].request is None
    assert len(kakao_calls) == len(crowd_calls) == 1


def test_dynamic_budget_subtracts_route_lookup_and_preserves_reserve(routes, monkeypatch):
    _route_calls, crowd_calls = _setup(routes, monkeypatch)
    original = routes.tmap.query
    def delayed(query):
        time.sleep(0.15)
        return original(query)
    monkeypatch.setattr(routes.tmap, "query", delayed)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.8)
    ready = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-budget"})
    assert ready.status_code == 200
    assert len(crowd_calls) == 1
    assert 0 < crowd_calls[0][1] < 0.8
    metrics = ready.json()["crowd_collection_diagnostics"]
    assert metrics["route_lookup_elapsed_ms"] >= 100
    assert metrics["response_reserve_ms"] == 150


def test_no_remaining_budget_returns_insufficient_without_crowd_fetch(routes, monkeypatch):
    _route_calls, crowd_calls = _setup(routes, monkeypatch)
    original = routes.tmap.query
    def delayed(query):
        time.sleep(0.06)
        return original(query)
    monkeypatch.setattr(routes.tmap, "query", delayed)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.19)
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "v2-no-time"})
    assert response.status_code == 200
    body = response.json()
    if body.get("crowd_status") == "pending":
        assert body.get("recommended_candidate_id") is None
    else:
        assert body["crowd_comparison_status"] == "insufficient"
        assert body["crowd_comparison_reason"] == "insufficient_sync_time"
        assert body["recommended_candidate_id"] is None
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1", "c2"]
    assert body["route_recommendations"]["fastest"]["candidate_id"] == "c1"
    assert body["route_recommendations"]["less_crowded"]["status"] == "insufficient"
    assert crowd_calls == []


@pytest.mark.parametrize("reason", ["population_area_budget_exceeded", "population_collection_timeout"])
def test_collection_guard_failure_preserves_default_route(routes, monkeypatch, reason):
    _setup(routes, monkeypatch)
    async def insufficient(candidates, *, provider, timeout_s, decision_deadline=None):
        result = evaluate_crowd_v2(candidates, [], [], evidence_kind="unknown")
        return {**result, "reason": reason,
                "collection_diagnostics": {"area_lookup_count": 9, "external_api_call_count": None}}
    monkeypatch.setattr(route_crowding, "collect_v2_comparison", insufficient)
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": f"v2-{reason}"})
    assert response.status_code == 200
    body = response.json()
    assert body["crowd_comparison_status"] == "insufficient"
    assert body["crowd_comparison_reason"] == reason
    assert body["recommended_candidate_id"] is None
    assert all(item["crowd_evidence_v2"]["score"] is None for item in body["route_candidates"])
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1", "c2"]
    assert body["route_recommendations"]["fastest"]["candidate_id"] == "c1"


def test_tmap_persists_pathless_v2_summary_in_existing_evidence(routes):
    captured = {}
    routes.service._store = SimpleNamespace(finish=lambda *args, **kwargs: captured.update(kwargs))
    source = _result("tmap", routes.clock.now.isoformat())
    summary = route_crowding.v2_response_summary(_mock_comparison(source.candidates))
    record = SimpleNamespace(route_id="rr_test", route_key="key", control=SimpleNamespace(version="v1"),
                             crowd_v2=summary, source_type="fresh")
    outcome = real_routes._CachedRoute("key", routes.clock.now, source)
    routes.service._persist_result(record, outcome)
    persisted = captured["result"]
    evidence = json.loads(persisted["evidence"])
    candidates = json.loads(persisted["candidates"])
    assert evidence["crowd_v2"]["recommended_candidate_id"] == "c2"
    assert "path" not in persisted["evidence"]
    assert all("path" not in json.dumps(item) for item in candidates)
    assert routes.service._db_match_results.get("rr_test") is None
