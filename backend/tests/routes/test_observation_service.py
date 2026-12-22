"""Offline contract from CityData observations to the API and deterministic agent."""
import asyncio
import pytest
from datetime import datetime, timezone
from itertools import permutations

from agents.roles.route import RouteAgent, crowd_decision_notice
from api.services import route_crowding, seoul_crowd
from api.services.route_comparison import attach_recommendations


def make_response(monkeypatch):
    candidates = [dict(candidate_id=f"c{i}", duration_min=30+i, transfers=i-1,
                       walk_m=100, legs=[{"mode":"walk"}], summary="모의 도보 경로") for i in (1,2,3)]
    monkeypatch.setattr(seoul_crowd, "uses_real_crowd", lambda: True)

    async def collect(items, **kwargs):
        stamp = datetime.now(timezone.utc).isoformat()
        walks = [dict(candidate_id=c["candidate_id"], provided_walk_distance_m=100,
                      provided_walk_minutes=2, distance_coverage=1, areas=[dict(
                      source="seoul_citydata", area_id=c["candidate_id"], status="available",
                      observed_at=stamp, distance_m=100, estimated_minutes=2,
                      level="여유" if c["candidate_id"]=="c2" else "붐빔")]) for c in items]
        return walks, []

    monkeypatch.setattr(route_crowding, "collect_walk_and_station_population_evidence", collect)
    for items in permutations(candidates):
        items=list(items)
        comparison=asyncio.run(route_crowding.collect_v2_comparison(items, provider="kakao"))
        summary=route_crowding.v2_response_summary(comparison)
        body=route_crowding.attach_v2_response(dict(route_candidates=items, route_request_id="test-route",
            route_status="ready", completed_valid_route=True, provider="kakao", travel_mode="transit",
            route_preference="less_crowded", direction="return", origin={}, destination={}, notices=[], is_mock=False), summary)
        body=asyncio.run(attach_recommendations(body))
        d=body["observation_decision"]
        assert len(d["pairs"])==3 and d["candidate_id"]=="c2" and d["scope"]=="observed_segments"
        assert body["route_recommendations"]["less_crowded"]["candidate_id"]=="c2"
        chat=RouteAgent._interpret({"ok":True,"data":body},"request_return_route")
        assert crowd_decision_notice(body) in chat.answer and chat.evidence["observation_decision"]==d
    return body


def test_three_candidates_and_chat(monkeypatch):
    make_response(monkeypatch)


def test_incomparable_third_vetoes_pair_winner():
    from api.services.route_observation_comparison import decide_observation_scope
    candidates=[dict(candidate_id=i,duration_min=30,transfers=0) for i in "abc"]
    result=decide_observation_scope(candidates,dict(evaluated_at="mock",candidates={},
        pairs=[dict(left=a,right=b,P=p,S="insufficient_coverage",conflict=False) for a,b,p in
               [("a","b","left_lower"),("a","c","coverage_gap"),("b","c","coverage_gap")]]))
    assert result["candidate_id"] is None

    assert result["guide"]["kind"] == "partial"
    assert "경로 1" in result["guide"]["summary"]
    assert result["guide"]["routes"]["c"]["walk"] == "미관측"


def test_conflicts_are_disclosed_and_no_full_recommendation():
    from api.services.route_observation_comparison import decide_observation_scope
    rows = [dict(candidate_id=i, duration_min=t, transfers=1) for i,t in [("a",38),("b",49)]]
    comparison = dict(evaluated_at="mock", candidates={}, pairs=[
        dict(left="a", right="b", P="right_lower", S="left_lower", conflict=True)])
    decision = decide_observation_scope(rows, comparison)
    assert not decision["candidate_id"]
    assert len(decision["guide"]["differences"]) == 2
    assert "11분 더" in decision["guide"]["summary"]
    assert decide_observation_scope(rows[:1], comparison)["guide"]["kind"] == "general"


@pytest.mark.parametrize("scope,candidate_id,expected", [
    ("observed_segments", "c2", "c2"),
    ("observed_segments", "unknown", None),
    ("observation_only", None, None),
    ("withheld", None, None),
    ("observation_only", "c2", None),
])
def test_only_valid_observed_decision_can_propose(scope, candidate_id, expected):
    body = dict(route_status="ready", is_mock=False, crowd_comparison_status="compared",
                score_version="crowd-v2", recommended_candidate_id="c1",
                route_candidates=[dict(candidate_id="c1", duration_min=30, transfers=0, walk_m=100),
                                  dict(candidate_id="c2", duration_min=35, transfers=1, walk_m=120)],
                observation_decision=dict(scope=scope, candidate_id=candidate_id, message="관측 구간 판정"))
    result = asyncio.run(attach_recommendations(body))
    assert result["recommended_candidate_id"] == expected
    assert result["route_recommendations"]["less_crowded"]["candidate_id"] == expected
    assert result["route_recommendations"]["less_crowded"]["status"] == (
        "available" if expected else "insufficient")


def test_legacy_weighted_result_without_decision_does_not_propose():
    body = dict(route_status="ready", is_mock=False, crowd_comparison_status="compared",
                score_version="crowd-v2", recommended_candidate_id="c1",
                route_candidates=[dict(candidate_id="c1", duration_min=30, transfers=0, walk_m=100)])
    result = asyncio.run(attach_recommendations(body))
    assert result["recommended_candidate_id"] is None
    assert result["route_recommendations"]["less_crowded"]["status"] == "insufficient"
