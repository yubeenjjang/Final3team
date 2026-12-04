"""Pure STEP 09 scoring and protection policy tests; no live provider calls."""

from copy import deepcopy

from api.services.route_crowding_v2 import evaluate_crowd_v2


def candidate(code, duration=20, transfers=1, modes=("walk", "subway")):
    return {"candidate_id": code, "duration_min": duration, "transfers": transfers,
            "legs": [{"mode": mode} for mode in modes]}


def walk(code, score=50, rate=0.8, *, missing=False, status="available"):
    return {"candidate_id": code, "status": status, "p_partial_score": score,
            "time_coverage": rate, "distance_coverage": rate,
            "first_access_walk_missing": missing, "last_access_walk_missing": False,
            "whole_route_coverage_known": not missing}


def station(code, score=50, rate=0.8, *, count=2, status="available"):
    return {"candidate_id": code, "status": status, "s_partial_score": score,
            "population_observation_rate": rate, "scored_point_count": count,
            "deduplicated_count": 0}


def compare(candidates=None, walks=None, stations=None, roads=(), *, kind="synthetic"):
    candidates = candidates or [candidate("a"), candidate("b", 24, 2)]
    walks = walks or [walk("a"), walk("b")]
    stations = stations or [station("a"), station("b")]
    return evaluate_crowd_v2(candidates, walks, stations, roads, evidence_kind=kind)


def test_normal_ps_tf_score_and_lower_score_wins_without_input_mutation():
    candidates = [candidate("a", 20, 0), candidate("b", 24, 1)]
    original = deepcopy(candidates)
    result = compare(candidates, [walk("a", 80), walk("b", 20)],
                     [station("a", 80), station("b", 20)])
    assert result["crowd_comparison_status"] == "compared"
    assert result["score_version"] == "crowd-v2" and result["is_mock"]
    assert result["candidate_order"] == ["a", "b"]
    assert result["ranked_comparable_candidate_ids"] == ["b", "a"]
    assert result["recommended_candidate_id"] == "b"
    assert result["evaluations"][0]["score"] == 60
    assert result["evaluations"][1]["score"] == 20.83
    assert result["evaluations"][1]["components"]["R"] is None
    assert candidates == original


def test_coverage_60_percent_boundary_and_below():
    result = compare(walks=[walk("a", rate=0.6), walk("b", rate=0.6)],
                     stations=[station("a", rate=0.6), station("b", rate=0.6)])
    assert result["crowd_comparison_status"] == "compared"
    low = compare(walks=[walk("a", rate=0.5999), walk("b", rate=0.6)],
                  stations=[station("a", rate=0.6), station("b", rate=0.6)])
    assert low["crowd_comparison_status"] == "insufficient"
    assert all(item["score"] is None for item in low["evaluations"])


def test_coverage_gap_20_points_boundary_and_over():
    okay = compare(walks=[walk("a", rate=0.6), walk("b", rate=0.8)],
                   stations=[station("a", rate=0.6), station("b", rate=0.8)])
    assert okay["crowd_comparison_status"] == "compared"
    over = compare(walks=[walk("a", rate=0.6), walk("b", rate=0.801)],
                   stations=[station("a", rate=0.6), station("b", rate=0.8)])
    assert over["reason"] == "coverage_gap"
    assert over["candidate_order"] == ["a", "b"]


def test_fewer_than_two_candidates_keeps_default_order_and_null_totals():
    result = compare(walks=[walk("a", status="stale"), walk("b")])
    assert result["reason"] == "fewer_than_two_comparable_candidates"
    assert result["recommended_candidate_id"] is None
    assert result["candidate_order"] == ["a", "b"]
    assert all(item["score"] is None for item in result["evaluations"])


def test_missing_unknown_stale_and_access_walk_are_not_zero_scores():
    for bad in (walk("a", score=None), walk("a", status="unknown"),
                walk("a", status="stale"), walk("a", missing=True)):
        result = compare(walks=[bad, walk("b")])
        assert result["crowd_comparison_status"] == "insufficient"
        assert result["evaluations"][0]["score"] is None
    missing_access = compare(walks=[walk("a", missing=True), walk("b")])
    assert missing_access["reason"] == "different_access_walk_coverage"
    assert missing_access["evaluations"][0]["coverage_scope"] == "provided_walk_only"


def test_same_missing_access_pattern_compares_only_observed_segments():
    candidates = [candidate("a", 34), candidate("b", 40), candidate("c", 43)]
    walks = [walk("a", rate=0.18, missing=True), walk("b", score=20, rate=1.0, missing=True),
             walk("c", score=40, rate=1.0, missing=True)]
    stations = [station("a", rate=0.25), station("b", score=20, rate=0.75),
                station("c", score=40, rate=0.75)]
    result = compare(candidates, walks, stations, kind="observed")
    assert result["crowd_comparison_status"] == "compared"
    assert result["reason"] == "observed_segments_with_missing_access_walk"
    assert result["recommended_candidate_id"] == "b"
    assert result["evaluations"][0]["score"] is None
    assert result["evaluations"][1]["coverage_scope"] == "provided_walk_only"


def test_station_fully_deduplicated_is_not_observation_failure_or_zero():
    dedup = station("a", score=None, count=0, status="deduplicated")
    dedup["population_observation_rate"] = 1.0
    dedup["deduplicated_count"] = 2
    result = compare(stations=[dedup, station("b")])
    assert result["crowd_comparison_status"] == "insufficient"
    assert dedup["deduplicated_count"] == 2
    assert result["evaluations"][0]["components"]["S"] is None
    assert "insufficient_station_observation" in result["evaluations"][0]["reasons"]


def test_bus_road_unverified_cannot_use_redistributed_weights():
    candidates = [candidate("a", modes=("walk", "subway", "bus")),
                  candidate("b", 24, modes=("walk", "subway", "bus"))]
    roads = [{"candidate_id": code, "R": None, "included_in_score": False, "status": "unknown"}
             for code in ("a", "b")]
    result = compare(candidates, roads=roads)
    assert result["crowd_comparison_status"] == "insufficient"
    assert all("road_score_unverified" in item["reasons"] for item in result["evaluations"])
    assert all(item["components"]["R"] is None for item in result["evaluations"])


def test_different_transport_mode_and_missing_signal_are_not_compared():
    candidates = [candidate("a"), candidate("b", 24, modes=("walk",))]
    result = compare(candidates)
    assert result["crowd_comparison_status"] == "insufficient"
    assert "unsupported_mode_composition" in result["evaluations"][1]["reasons"]
    no_station = compare(stations=[station("a"), station("b", status="not_applicable")])
    assert no_station["crowd_comparison_status"] == "insufficient"


def test_detour_15_minutes_and_30_percent_both_apply():
    okay = compare([candidate("a", 50), candidate("b", 65)])
    assert okay["crowd_comparison_status"] == "compared"
    over_minutes = compare([candidate("a", 60), candidate("b", 76)])
    assert over_minutes["crowd_comparison_status"] == "insufficient"
    over_ratio = compare([candidate("a", 20), candidate("b", 26.1)])
    assert over_ratio["crowd_comparison_status"] == "insufficient"


def test_tie_break_duration_then_transfers_then_original_position():
    same = [candidate("a", 20, 0), candidate("b", 20, 0)]
    result = compare(same)
    assert result["candidate_order"] == ["a", "b"]
    shorter = compare([candidate("a", 21, 0), candidate("b", 20, 0)])
    assert shorter["ranked_comparable_candidate_ids"] == ["b", "a"]
    tied = compare([candidate("b", 20, 1), candidate("a", 20, 0)],
                   [walk("b", 45.2381), walk("a", 50)],
                   [station("b", 50), station("a", 50)])
    assert tied["evaluations"][0]["score"] == tied["evaluations"][1]["score"]
    assert tied["candidate_order"] == ["b", "a"]
    assert tied["ranked_comparable_candidate_ids"] == ["a", "b"]


def test_origin_and_invalid_input_fail_closed():
    assert compare(kind="unknown")["reason"] == "unverified_evidence_origin"
    assert compare([candidate("a"), candidate("a")])["reason"] == "invalid_candidate_ids"
    mocked = [walk("a"), walk("b")]
    mocked[0]["is_mock"] = True
    assert compare(walks=mocked, kind="observed")["reason"] == "synthetic_evidence_claimed_as_observed"
