"""STEP 09 follow-up: bounded P/S collection and explicit recommendation contract."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.services import route_crowding
from api.services.route_crowding_v2 import evaluate_crowd_v2
from api.services.route_station_population import (
    PopulationCollectionBudgetExceeded, evaluate_walk_and_station_population,
)
from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def _catalog():
    def square(code, west, east):
        ring = [[37.49, west], [37.49, east], [37.51, east], [37.51, west], [37.49, west]]
        return SeoulArea(code, code, [[ring]])
    return SeoulAreaCatalog((square("A", 126.98, 127.00), square("B", 127.00, 127.02)), "synthetic")


def _route(code="c", *, provider="tmap"):
    board = {"name": "가역", "lat": 37.5, "lng": 126.99}
    alight = {"name": "나역", "lat": 37.5, "lng": 127.01}
    stops = [dict(board), dict(alight)]
    if provider == "kakao":
        stops = [{"name": item["name"]} for item in stops]
    return {"candidate_id": code, "duration_min": 20, "transfers": 0, "legs": [
        {"mode": "walk", "duration_min": 4, "path": [[37.5, 126.988], [37.5, 126.991]]},
        {"mode": "subway", "line": "1호선", "stops": stops,
         "path": [[37.5, 126.99], [37.5, 127.01]]},
        {"mode": "walk", "duration_min": 4, "path": [[37.5, 127.009], [37.5, 127.012]]},
    ]}


STATIONS = ({"station_id": "s1", "name": "가역", "line": "1호선", "lat": 37.5, "lng": 126.99},
            {"station_id": "s2", "name": "나역", "line": "1호선", "lat": 37.5, "lng": 127.01})


def _reading(area):
    return SimpleNamespace(status="ok", data=SimpleNamespace(congest_level="보통", observed_at=NOW))


def test_shared_area_budget_counts_unique_service_lookups_not_external_calls():
    calls = []
    async def fetch(area):
        calls.append(area.code)
        return _reading(area)
    metrics = {}
    walk, station = asyncio.run(evaluate_walk_and_station_population(
        [_route()], fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
        now=NOW, max_area_lookups=2, diagnostics=metrics,
    ))
    assert sorted(calls) == ["A", "B"]
    assert metrics["target_area_count"] == metrics["area_lookup_count"] == 2
    assert metrics["external_api_call_count"] is None
    assert metrics["status"] == "complete"
    assert metrics["excluded_area_count"] == 0
    assert metrics["walk_observation"][0]["distance_coverage"] == 1
    assert sum(metrics["walk_observation"][0]["loss_distance_m"].values()) == 0
    assert metrics["station_observation"][0]["station_match_rate"] == 1
    assert metrics["station_observation"][0]["population_observation_rate"] == 1
    assert sum(metrics["station_observation"][0]["observation_loss_point_count"].values()) == 0
    assert walk[0]["status"] == "available"
    assert station[0]["deduplicated_count"] == 2


def test_candidate_area_diagnostics_separate_shared_and_unique_observation():
    first = _route("first")
    second = _route("second")
    second["legs"] = second["legs"][:-1]
    second["legs"][1]["stops"][-1]["name"] = "없는역"
    async def fetch(area):
        return _reading(area)
    metrics = {}
    asyncio.run(evaluate_walk_and_station_population(
        [first, second], fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
        now=NOW, diagnostics=metrics,
    ))
    by_id = {item["candidate_id"]: item for item in metrics["candidate_area_observation"]}
    assert metrics["common_observed_area_codes"] == ["A"]
    assert by_id["first"]["individual_observed_area_codes"] == ["B"]
    assert by_id["second"]["individual_observed_area_codes"] == []
    assert by_id["first"]["station_target_points"] == 2
    assert by_id["second"]["station_fresh_points"] == 1
    assert by_id["first"]["areas"][1]["walk_distance_m"] > 0
    assert by_id["first"]["areas"][1]["observed_walk_minutes"] > 0
    assert metrics["coverage_gap"]["S_rate"] == 0.5


def test_area_diagnostics_keep_failure_and_stale_distinct():
    async def failed_fetch(area):
        if area.code == "B":
            raise RuntimeError("mock lookup failure")
        return _reading(area)
    failed = {}
    asyncio.run(evaluate_walk_and_station_population(
        [_route()], failed_fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
        now=NOW, diagnostics=failed,
    ))
    area = failed["candidate_area_observation"][0]["areas"][1]
    assert area["area_id"] == "B"
    assert area["walk_loss_reason"] == "observation_failed"
    assert area["station_loss_points"] == {"api_failure": 1}

    async def stale_fetch(area):
        if area.code == "B":
            return SimpleNamespace(status="ok", data=SimpleNamespace(
                congest_level="보통", observed_at=NOW - timedelta(minutes=46)))
        return _reading(area)
    stale = {}
    asyncio.run(evaluate_walk_and_station_population(
        [_route()], stale_fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
        now=NOW, diagnostics=stale,
    ))
    area = stale["candidate_area_observation"][0]["areas"][1]
    assert area["walk_loss_reason"] == "stale_observation"
    assert area["station_loss_points"] == {"stale_observation": 1}


def test_budget_excess_fails_before_any_lookup():
    calls = []
    async def fetch(area):
        calls.append(area.code)
        return _reading(area)
    metrics = {}
    with pytest.raises(PopulationCollectionBudgetExceeded):
        asyncio.run(evaluate_walk_and_station_population(
            [_route()], fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
            now=NOW, max_area_lookups=1, diagnostics=metrics,
        ))
    assert calls == []
    assert metrics["status"] == "budget_exceeded"
    assert metrics["walk_observation"][0]["status"] == "budget_exceeded"
    assert metrics["walk_observation"][0]["budget_blocked_distance_m"] > 0
    assert metrics["walk_observation"][0]["budget_blocked_minutes"] > 0
    assert metrics["area_lookup_count"] == 0


def test_timeout_cancels_owned_background_tasks():
    cancelled = []
    async def fetch(area):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(area.code)
            raise
    async def scenario():
        metrics = {}
        with pytest.raises(TimeoutError):
            await evaluate_walk_and_station_population(
                [_route()], fetch, provider="tmap", catalog=_catalog(), stations=STATIONS,
                now=NOW, max_area_lookups=2, timeout_s=0.02, diagnostics=metrics,
            )
        assert metrics["status"] == "timeout"
        assert sorted(cancelled) == ["A", "B"]
        assert len(asyncio.all_tasks()) == 1  # only this scenario remains
    asyncio.run(scenario())


def test_kakao_missing_access_remains_insufficient_but_complete_walks_can_compare():
    candidates = [_route("a", provider="kakao"), _route("b", provider="kakao")]
    for candidate in candidates:
        candidate["legs"] = candidate["legs"][1:2]
    async def fetch(area):
        return _reading(area)
    walk, station = asyncio.run(evaluate_walk_and_station_population(
        candidates, fetch, provider="kakao", catalog=_catalog(), stations=STATIONS, now=NOW,
    ))
    assert all(item["first_access_walk_missing"] and item["last_access_walk_missing"] for item in walk)
    assert evaluate_crowd_v2(candidates, walk, station, evidence_kind="synthetic")["crowd_comparison_status"] == "insufficient"
    complete = [_route("a", provider="kakao"), _route("b", provider="kakao")]
    walk, station = asyncio.run(evaluate_walk_and_station_population(
        complete, fetch, provider="kakao", catalog=_catalog(), stations=STATIONS, now=NOW,
    ))
    # Both stations share observed walk areas, so S has no independent score.
    assert all(item["status"] == "deduplicated" for item in station)
    assert evaluate_crowd_v2(complete, walk, station, evidence_kind="synthetic")["crowd_comparison_status"] == "insufficient"
    # A complete-walk Kakao candidate can pass if independent S observations exist.
    independent_station = [dict(item, status="available", s_partial_score=33.33,
                                scored_point_count=1, population_observation_rate=1.0)
                           for item in station]
    assert evaluate_crowd_v2(complete, walk, independent_station,
                             evidence_kind="synthetic")["crowd_comparison_status"] == "compared"


def test_three_candidates_keep_default_order_separate_from_recommendation():
    candidates = [{"candidate_id": code, "duration_min": 20, "transfers": 0,
                   "legs": [{"mode": "walk"}, {"mode": "subway"}]}
                  for code in ("x", "a", "b")]
    walks = [{"candidate_id": code, "status": "available", "p_partial_score": score,
              "time_coverage": rate, "distance_coverage": rate}
             for code, score, rate in (("x", 10, 0.2), ("a", 80, 0.8), ("b", 20, 0.8))]
    stations = [{"candidate_id": code, "status": "available", "s_partial_score": score,
                 "population_observation_rate": 0.8, "scored_point_count": 2}
                for code, score in (("x", 10), ("a", 80), ("b", 20))]
    result = evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic")
    assert result["crowd_comparison_status"] == "compared"
    assert result["candidate_order"] == ["x", "a", "b"]
    assert result["recommended_candidate_id"] == "b"
    assert result["ranked_comparable_candidate_ids"] == ["b", "a"]
    summary = route_crowding.v2_response_summary(result)
    assert summary["comparison_scope"] == "comparable_subset"
    assert summary["excluded_candidates"] == [{"candidate_id": "x", "reasons": ["insufficient_walk_observation"]}]
    walks[0]["time_coverage"] = walks[0]["distance_coverage"] = 0.8
    complete = route_crowding.v2_response_summary(
        evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic"))
    assert complete["comparison_scope"] == "all_candidates"
    assert complete["excluded_candidates"] == []


def test_invalid_range_nan_and_unrounded_ranking():
    candidates = [{"candidate_id": code, "duration_min": 20, "transfers": 0,
                   "legs": [{"mode": "walk"}, {"mode": "subway"}]}
                  for code in ("b", "a")]
    def evidence(scores):
        walks = [{"candidate_id": code, "status": "available", "p_partial_score": score,
                  "time_coverage": 0.8, "distance_coverage": 0.8}
                 for code, score in scores]
        stations = [{"candidate_id": code, "status": "available", "s_partial_score": 50,
                     "population_observation_rate": 0.8, "scored_point_count": 2}
                    for code in ("b", "a")]
        return walks, stations
    walks, stations = evidence((("b", 50.002), ("a", 50.001)))
    result = evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic")
    assert result["evaluations"][0]["score"] == result["evaluations"][1]["score"]
    assert result["ranked_comparable_candidate_ids"] == ["a", "b"]
    for value in (float("nan"), float("inf"), -1, 101):
        walks[0]["p_partial_score"] = value
        assert evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic")["crowd_comparison_status"] == "insufficient"
    walks, stations = evidence((("b", 50), ("a", 50)))
    walks[0]["distance_coverage"] = 1.01
    assert evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic")["crowd_comparison_status"] == "insufficient"
    candidates[0]["duration_min"] = float("nan")
    assert evaluate_crowd_v2(candidates, walks, stations, evidence_kind="synthetic")["crowd_comparison_status"] == "insufficient"


def test_internal_default_flow_does_not_fetch_road(monkeypatch):
    import api.services as services
    monkeypatch.setattr(services, "seoul_crowd", SimpleNamespace(uses_real_crowd=lambda: True), raising=False)
    async def population(*args, **kwargs):
        kwargs["diagnostics"].update(status="complete", area_lookup_count=0)
        return [], []
    async def forbidden_road(*args, **kwargs):
        raise AssertionError("road diagnostic must be opt-in")
    monkeypatch.setattr(route_crowding, "collect_walk_and_station_population_evidence", population)
    monkeypatch.setattr(route_crowding, "collect_bus_road_mapping_evidence", forbidden_road)
    result = asyncio.run(route_crowding.collect_v2_comparison([_route()], provider="tmap"))
    assert result["crowd_comparison_status"] == "insufficient"
    assert result["candidate_order"] == ["c"]


@pytest.mark.parametrize("failure,reason", [
    (PopulationCollectionBudgetExceeded("limit"), "population_area_budget_exceeded"),
    (TimeoutError("deadline"), "population_collection_timeout"),
])
def test_internal_collection_failure_preserves_default_order(monkeypatch, failure, reason):
    import api.services as services
    monkeypatch.setattr(services, "seoul_crowd", SimpleNamespace(uses_real_crowd=lambda: True), raising=False)
    async def population(*args, **kwargs):
        raise failure
    monkeypatch.setattr(route_crowding, "collect_walk_and_station_population_evidence", population)
    candidates = [_route("a"), _route("b")]
    result = asyncio.run(route_crowding.collect_v2_comparison(candidates, provider="tmap"))
    assert result["crowd_comparison_status"] == "insufficient"
    assert result["reason"] == reason
    assert result["candidate_order"] == ["a", "b"]
    assert result["recommended_candidate_id"] is None
