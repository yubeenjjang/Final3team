import asyncio

from api.services import route_comparison


def test_five_criteria_use_only_existing_candidates(monkeypatch):
    candidates = [
        {"candidate_id": "c1", "duration_min": 20, "walk_m": 800, "transfers": 2},
        {"candidate_id": "c2", "duration_min": 30, "walk_m": 100, "transfers": 1},
        {"candidate_id": "c3", "duration_min": 25, "walk_m": 400, "transfers": 0},
    ]
    monkeypatch.setattr(route_comparison, "rank_accessible_candidates", lambda rows: [
        {**row, "accessible_status": "unverified"} for row in rows
    ])

    async def no_crowd(body):
        return {**body, "crowd_comparison_status": "insufficient"}

    monkeypatch.setattr(route_comparison, "enrich_route_response", no_crowd)
    result = asyncio.run(route_comparison.attach_recommendations({
        "route_status": "ready", "route_candidates": candidates, "is_mock": False,
    }))
    recommendations = result["route_recommendations"]
    assert {key: recommendations[key]["candidate_id"] for key in
            ("fastest", "min_walk", "fewest_transfers")} == {
                "fastest": "c1", "min_walk": "c2", "fewest_transfers": "c3",
            }
    assert recommendations["less_crowded"]["status"] == "insufficient"
    assert recommendations["accessible"]["status"] == "insufficient"
    assert result["route_candidates"] == candidates


def test_v2_coverage_gap_keeps_observed_evidence_and_null_recommendation(monkeypatch):
    monkeypatch.setattr(route_comparison, "rank_accessible_candidates", lambda rows: rows)
    evidence = {"status": "insufficient", "score": None,
                "signals": {"P": {"status": "available", "areas": [{"level": "여유", "status": "available"}]}}}
    candidate = {"candidate_id": "c1", "duration_min": 20, "walk_m": 100,
                 "transfers": 0, "crowd_evidence_v2": evidence}
    result = asyncio.run(route_comparison.attach_recommendations({
        "route_status": "ready", "is_mock": False, "score_version": "crowd-v2",
        "crowd_comparison_status": "insufficient", "crowd_comparison_reason": "coverage_gap",
        "recommended_candidate_id": None, "route_candidates": [candidate],
    }))
    assert result["route_recommendations"]["less_crowded"]["candidate_id"] is None
    assert "관측 범위" in result["route_recommendations"]["less_crowded"]["reason"]
    assert result["route_candidates"][0]["crowd_evidence_v2"] == evidence
