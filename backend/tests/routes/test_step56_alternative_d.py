"""STEP 56 — Alternative D selection engine, subset fairness, and unified contract tests.

The tests run offline with synthetic observations and a synthetic Line 9 workbook.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api.services import route_crowding, seoul_crowd
from api.services.route_observation_comparison import (
    compare_observed_segments,
    decide_observation_scope,
    evaluate_citydata_subset_comparison,
)
from api.services.route_public_context import (
    initial_experimental_evidence,
    selected_experimental_evidence,
)
from api.services.route_station_population import evaluate_station_population
from api.services.route_step47_multisource_selection import (
    build_crowd_decision_view,
    select_less_crowded_candidate,
)
from api.services.seoul_areas import load_catalog
from tests.routes.synthetic_public_data import synthetic_line9_dir  # noqa: F401

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 14, 17, 30, tzinfo=KST)
ROOT = Path(__file__).resolve().parents[3]
STEP45_DIR = ROOT / "output" / "open_data" / "step45"


def _station_evidence(candidate_id: str, area_levels: list[tuple[str, str] | None], *, age_min: int = 10) -> dict:
    stamp = (NOW - timedelta(minutes=age_min)).isoformat()
    points = []
    fresh = 0
    for idx, item in enumerate(area_levels):
        if item is None:
            points.append({"station_id": f"st_{idx}", "status": "unknown", "loss_reason": "outside_observation_areas"})
        else:
            area_id, level = item
            fresh += 1
            points.append({
                "station_id": f"st_{idx}",
                "area_id": area_id,
                "source": "seoul_citydata",
                "status": "available",
                "level": level,
                "observed_at": stamp,
            })
    return {
        "candidate_id": candidate_id,
        "target_point_count": len(area_levels),
        "fresh_observation_count": fresh,
        "points": points,
    }


def _walk_evidence(candidate_id: str, area_levels: list[tuple[str, str, float]] | None, *, missing_access: bool = True) -> dict:
    if not area_levels:
        return {
            "candidate_id": candidate_id,
            "provided_walk_distance_m": None,
            "provided_walk_minutes": None,
            "distance_coverage": None,
            "areas": [],
            "first_access_walk_missing": missing_access,
            "last_access_walk_missing": missing_access,
        }
    stamp = (NOW - timedelta(minutes=10)).isoformat()
    total_d = sum(d for _, _, d in area_levels)
    return {
        "candidate_id": candidate_id,
        "provided_walk_distance_m": total_d,
        "provided_walk_minutes": max(1.0, total_d / 60.0),
        "distance_coverage": 1.0,
        "first_access_walk_missing": missing_access,
        "last_access_walk_missing": missing_access,
        "areas": [
            {
                "source": "seoul_citydata",
                "area_id": area_id,
                "status": "available",
                "level": level,
                "observed_at": stamp,
                "distance_m": dist_m,
                "estimated_minutes": max(0.5, dist_m / 60.0),
            }
            for area_id, level, dist_m in area_levels
        ],
    }


def test_step55_station_recovery_and_subset_fairness_unblocks_c1_vs_c2_over_c4():
    # Synthetic OD modeled on STEP 53/55:
    # c1 (fastest 26m, 5->3), c2 (31m, 5->9 with 9호선 고속터미널 POI017 recovered + 5호선 광화문 nested overlap),
    # c4 (32m, bus+subway where P=0%, S=50% and bus ride is unobserved).
    cands = [
        {"candidate_id": "c1", "duration_min": 26, "transfers": 1, "modes": ["walk", "subway"], "legs": [
            {"mode": "subway", "duration_min": 21, "line": "5호선",
             "stops": [{"name": "광화문", "lat": 37.571026, "lng": 126.976669},
                       {"name": "종로3가", "lat": 37.571607, "lng": 126.991806}]},
            {"mode": "walk", "duration_min": 5},
        ]},
        {"candidate_id": "c2", "duration_min": 31, "transfers": 1, "modes": ["walk", "subway"], "legs": [
            {"mode": "subway", "duration_min": 28, "line": "9호선",
             "stops": [{"name": "여의도", "lat": 37.521624, "lng": 126.924191},
                       {"name": "고속터미널", "lat": 37.505617, "lng": 127.004145}]},
            {"mode": "walk", "duration_min": 3},
        ]},
        {"candidate_id": "c4", "duration_min": 32, "transfers": 1, "modes": ["walk", "bus", "subway"], "legs": [
            {"mode": "bus", "duration_min": 18, "line": "470"},
            {"mode": "subway", "duration_min": 14, "line": "3호선",
             "stops": [{"name": "종로3가"}, {"name": "고속터미널"}]},
        ]},
    ]
    # Verify STEP 55 station population handles 5호선 광화문 nested overlap & 9호선 고속터미널 strict inside.
    catalog = load_catalog()
    async def fake_area(area):
        from types import SimpleNamespace
        level = "약간 붐빔" if area.code in ("POI009", "POI088") else "여유"
        return SimpleNamespace(
            status="ok",
            data=SimpleNamespace(congest_level=level, observed_at=NOW - timedelta(minutes=5)),
        )

    st_res = asyncio.run(evaluate_station_population(cands[:2], fake_area, provider="tmap", catalog=catalog, now=NOW))
    assert st_res[0]["points"][0]["mapping_resolution"] == "nested_overlap_conservative"
    assert st_res[1]["points"][1]["area_id"] == "POI017"

    # Synthetic CityData P/S where c1 (S=100%, 보통) vs c2 (S=100%, 여유) are comparable,
    # while c4 has S=50%, P=0% (missing access walks across all).
    stations = [
        _station_evidence("c1", [("A1", "보통"), ("A2", "보통")]),
        _station_evidence("c2", [("A3", "여유"), ("A4", "여유")]),
        _station_evidence("c4", [("A5", "여유"), None]),
    ]
    walks = [
        _walk_evidence("c1", [("W1", "보통", 100.0)]),
        _walk_evidence("c2", [("W2", "여유", 90.0)]),
        _walk_evidence("c4", None),
    ]
    # Make c1 walk P = 45% (<60%) while S = 100%, matching STEP 53 access-walk limitation.
    walks[0]["provided_walk_distance_m"] = 220.0
    walks[0]["distance_coverage"] = 0.45

    observed = compare_observed_segments(["c1", "c2", "c4"], walks, stations, now=NOW, evidence_kind="synthetic")
    decision = decide_observation_scope(cands, observed)
    # Operational all-pairs veto remains untouched!
    assert decision["scope"] == "observation_only"
    assert decision["candidate_id"] is None

    # Alternative D subset comparison evaluates {c1, c2} on S and discloses c4!
    subset = decision["subset_comparison"]
    assert subset["status"] == "advantage"
    assert subset["candidate_id"] == "c2"
    assert subset["basis"] == ["S"]
    assert subset["compared_ids"] == ["c1", "c2"]
    assert subset["uncompared_eligible_ids"] == ["c4"]

    sel = select_less_crowded_candidate(cands, departure_at=NOW, now=NOW, citydata_decision=decision)
    assert sel["selection_status"] == "selected"
    assert sel["crowd_recommendation_mode"] == "live_observed_advantage"
    assert sel["selected_candidate_id"] == "c2"
    assert sel["compared_ids"] == ["c1", "c2"]
    assert sel["uncompared_eligible_ids"] == ["c4"]
    assert sel["uncompared_reasons"]["c4"]
    assert sel["whole_route_crowding_claim"] is False
    assert sel["operational_recommendation_unchanged"] is True


def test_coverage_gap_20pp_and_60pct_thresholds_are_never_relaxed():
    cands = [
        {"candidate_id": "c1", "duration_min": 26, "transfers": 1},
        {"candidate_id": "c2", "duration_min": 31, "transfers": 1},
    ]
    # c1 S = 75% (3/4), c2 S = 100% (4/4) -> 25%p gap (>20%p) MUST NOT be promoted!
    stations_gap = [
        _station_evidence("c1", [("A1", "붐빔"), ("A2", "붐빔"), ("A3", "붐빔"), None]),
        _station_evidence("c2", [("A4", "여유"), ("A5", "여유"), ("A6", "여유"), ("A7", "여유")]),
    ]
    obs_gap = compare_observed_segments(["c1", "c2"], [], stations_gap, now=NOW, evidence_kind="synthetic")
    sub_gap = evaluate_citydata_subset_comparison(cands, obs_gap)
    assert sub_gap["status"] == "insufficient"
    assert sub_gap["axes"]["S"]["status"] == "fewer_than_two_comparable"
    assert sub_gap["reason"] == "fewer_than_two_comparable"
    assert sub_gap["candidate_id"] is None
    assert sub_gap["excluded_reasons"]["c2"] == "coverage_gap"

    # c1 S = 50% (<60%), c2 S = 50% (<60%) -> MUST NOT be relaxed!
    stations_low = [
        _station_evidence("c1", [("A1", "붐빔"), None]),
        _station_evidence("c2", [("A2", "여유"), None]),
    ]
    obs_low = compare_observed_segments(["c1", "c2"], [], stations_low, now=NOW, evidence_kind="synthetic")
    sub_low = evaluate_citydata_subset_comparison(cands, obs_low)
    assert sub_low["status"] == "insufficient"
    assert sub_low["axes"]["S"]["status"] == "fastest_anchor_unobserved"
    assert sub_low["reason"] == "fastest_anchor_unobserved"
    assert sub_low["candidate_id"] is None


def test_fastest_route_inclusion_guard_blocks_detour_winner_when_c1_uncompared(synthetic_line9_dir):
    # Live Layer 1 guard: c1 (26m) is unobserved, c2 (31m) < c4 (32m) -> must NOT promote c2!
    cands = [
        {"candidate_id": "c1", "duration_min": 26, "transfers": 1, "modes": ["subway"], "legs": [
            {"mode": "subway", "duration_min": 26, "line": "2호선", "stops": [{"name": "시청"}, {"name": "강남"}]}]},
        {"candidate_id": "c2", "duration_min": 31, "transfers": 1, "modes": ["subway"], "legs": [
            {"mode": "subway", "duration_min": 31, "line": "9호선(급행)",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}]}]},
        {"candidate_id": "c4", "duration_min": 32, "transfers": 1, "modes": ["subway"], "legs": [
            {"mode": "subway", "duration_min": 32, "line": "9호선(일반)",
             "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}, {"name": "노들"}]}]},
    ]
    stations = [
        _station_evidence("c1", [None, None]),
        _station_evidence("c2", [("A1", "여유"), ("A2", "여유")]),
        _station_evidence("c4", [("A3", "붐빔"), ("A4", "붐빔")]),
    ]
    obs = compare_observed_segments(["c1", "c2", "c4"], [], stations, now=NOW, evidence_kind="synthetic")
    dec = decide_observation_scope(cands, obs)
    assert dec["subset_comparison"]["status"] == "insufficient"
    assert dec["subset_comparison"]["axes"]["S"]["status"] == "fastest_anchor_unobserved"
    assert dec["subset_comparison"]["reason"] == "fastest_anchor_unobserved"
    assert dec["subset_comparison"]["candidate_id"] is None

    live_blocked = select_less_crowded_candidate(
        cands, departure_at=NOW, now=NOW, citydata_decision=dec, enabled_sources={"citydata"},
    )
    assert live_blocked["selection_status"] == "withheld"
    assert live_blocked["selected_candidate_id"] is None
    assert live_blocked["reason"] == "fastest_anchor_unobserved"

    # Tier 2 guard: c1 is Line 2 (unsupported direction table), c2 vs c4 (Line 9) has c4 winner,
    # but c1 (fastest) is NOT in compared_ids -> must block detour promotion!
    t_am = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
    sel = select_less_crowded_candidate(cands, departure_at=t_am, now=t_am, timing_verified=True, step45_dir=synthetic_line9_dir)
    assert sel["selection_status"] == "withheld"
    assert sel["selected_candidate_id"] is None
    assert sel["crowd_recommendation_mode"] == "insufficient_observation"
    assert sel["reason"] == "fastest_route_not_in_compared_subset"


def test_unobserved_mode_risk_reversal_blocks_mixed_bus_winner_over_full_subway():
    # c1: 26m pure subway (all transit legs covered in Tier 2 and live S).
    # c4: 31m bus (18m, unobserved!) + 9호선(일반) (13m, low subway %).
    # c4 must NOT beat c1 in Tier 1 OR Tier 2 because c4's bus leg is completely unobserved!
    cands = [
        {"candidate_id": "c1", "duration_min": 26, "transfers": 0, "modes": ["subway"], "legs": [
            {"mode": "subway", "duration_min": 26, "line": "9호선(급행)",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}]}]},
        {"candidate_id": "c4", "duration_min": 31, "transfers": 1, "modes": ["bus", "subway"], "legs": [
            {"mode": "bus", "duration_min": 18, "line": "470"},
            {"mode": "subway", "duration_min": 13, "line": "9호선(일반)",
             "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}]}]},
    ]
    stations = [
        _station_evidence("c1", [("A1", "보통"), ("A2", "보통")]),
        _station_evidence("c4", [("A3", "여유"), ("A4", "여유")]),
    ]
    obs = compare_observed_segments(["c1", "c4"], [], stations, now=NOW, evidence_kind="synthetic")
    dec = decide_observation_scope(cands, obs)

    t_am = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
    sel = select_less_crowded_candidate(
        cands, departure_at=t_am, now=t_am, citydata_decision=dec, timing_verified=True, step45_dir=STEP45_DIR,
    )
    assert sel["selection_status"] == "withheld"
    assert sel["selected_candidate_id"] is None
    assert sel["crowd_recommendation_mode"] == "insufficient_observation"
    assert sel["reason"] == "unobserved_mode_risk_reversal_blocked"
    assert "bus_live" in sel["unobserved_risks"]["c4"]["unobserved_live_modes"]
    assert sel["applicability"]["c1"]["bus_vehicle_live"] == "not_applicable"
    assert sel["applicability"]["c4"]["bus_vehicle_live"] == "unobserved"


def test_four_state_modes_parity_and_historical_conditional(synthetic_line9_dir):
    cands = [
        {"candidate_id": "c1", "duration_min": 20, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 14, "line": "9호선(급행)",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}]},
            {"mode": "walk", "duration_min": 2}]},
        {"candidate_id": "c2", "duration_min": 24, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 18, "line": "9호선(일반)",
             "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}, {"name": "노들"}]},
            {"mode": "walk", "duration_min": 2}]},
        {"candidate_id": "c4", "duration_min": 25, "transfers": 1, "modes": ["walk", "bus"], "legs": [
            {"mode": "bus", "duration_min": 25, "line": "9999"}]},
    ]
    # Live parity on S across {c1, c2} (both 보통), while c4 has S=unobserved.
    stations_parity = [
        _station_evidence("c1", [("A1", "보통"), ("A2", "보통")]),
        _station_evidence("c2", [("A3", "보통"), ("A4", "보통")]),
        _station_evidence("c4", [None, None]),
    ]
    obs_parity = compare_observed_segments(["c1", "c2", "c4"], [], stations_parity, now=NOW, evidence_kind="synthetic")
    dec_parity = decide_observation_scope(cands, obs_parity)
    assert dec_parity["subset_comparison"]["status"] == "parity"

    # Case A: Live parity + Layer 2 historical subway advantage -> State 2: historical_subway_conditional!
    t_am = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
    hist_win = select_less_crowded_candidate(
        cands, departure_at=t_am, now=t_am, citydata_decision=dec_parity, timing_verified=True, step45_dir=synthetic_line9_dir,
    )
    assert hist_win["selection_status"] == "selected"
    assert hist_win["crowd_recommendation_mode"] == "historical_subway_conditional"
    assert hist_win["selected_candidate_id"] == "c2"
    assert hist_win["badge"]["title"] == "과거 차내 기준 제안"
    assert hist_win["badge"]["is_historical"] is True

    # Case B: Live parity + Layer 2 unavailable -> State 3: live_parity_fastest_fallback (selects c1)!
    parity_win = select_less_crowded_candidate(
        cands, departure_at=t_am, now=t_am, citydata_decision=dec_parity,
        enabled_sources={"citydata"},
    )
    assert parity_win["selection_status"] == "selected"
    assert parity_win["crowd_recommendation_mode"] == "live_parity_fastest_fallback"
    assert parity_win["selected_candidate_id"] == "c1"
    assert parity_win["badge"]["title"] == "혼잡 비슷 · 빠른 경로"
    assert parity_win["badge"]["is_live"] is True
    assert parity_win["uncompared_eligible_ids"] == ["c4"]

    crowded = [_station_evidence(cid, [(cid, "붐빔")]) for cid in ("c1", "c2")]
    crowded_obs = compare_observed_segments(["c1", "c2"], [], crowded, now=NOW, evidence_kind="synthetic")
    crowded_win = select_less_crowded_candidate(
        cands[:2], departure_at=NOW, now=NOW,
        citydata_decision=decide_observation_scope(cands[:2], crowded_obs), enabled_sources={"citydata"},
    )
    assert crowded_win["crowd_recommendation_mode"] == "insufficient_observation"
    assert crowded_win["selected_candidate_id"] is None


def test_unified_crowd_decision_across_v2_initial_and_selected_without_path_leak(monkeypatch, synthetic_line9_dir):
    cands = [
        {"candidate_id": "c1", "duration_min": 20, "transfers": 0, "walk_m": 100, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4, "path": [[37.52, 126.92], [37.521, 126.924]]},
            {"mode": "subway", "duration_min": 14, "line": "9호선(급행)", "vehicle_type": "급행",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}],
             "path": [[37.521624, 126.924191], [37.504810, 127.004914]]},
        ]},
        {"candidate_id": "c2", "duration_min": 24, "transfers": 0, "walk_m": 100, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4, "path": [[37.52, 126.92], [37.521, 126.924]]},
            {"mode": "subway", "duration_min": 18, "line": "9호선(일반)", "vehicle_type": "일반",
             "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}, {"name": "노들"}],
             "path": [[37.521624, 126.924191], [37.512887, 126.953222]]},
        ]},
    ]
    t_am = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
    monkeypatch.setattr(seoul_crowd, "uses_real_crowd", lambda: True)

    async def fake_collect(items, **kwargs):
        stamp = t_am.isoformat()
        kwargs["diagnostics"]["evaluated_at"] = stamp
        stations = [
            {
                "candidate_id": c["candidate_id"], "status": "available", "target_point_count": 2,
                "fresh_observation_count": 2, "deduplicated_count": 0,
                "points": [
                    {"station_id": "1", "line": "9호선", "area_id": "A1", "source": "seoul_citydata",
                     "status": "available", "level": "보통", "observed_at": stamp, "role": "board"},
                    {"station_id": "2", "line": "9호선", "area_id": "A2", "source": "seoul_citydata",
                     "status": "available", "level": "보통", "observed_at": stamp, "role": "alight"},
                ],
            }
            for c in items
        ]
        return [], stations

    monkeypatch.setattr(route_crowding, "collect_walk_and_station_population_evidence", fake_collect)
    comparison = asyncio.run(route_crowding.collect_v2_comparison(cands, provider="kakao"))
    summary = route_crowding.v2_response_summary(comparison)
    assert "path" not in json.dumps(summary, ensure_ascii=False)

    body = route_crowding.attach_v2_response(
        {
            "route_request_id": "RR56", "route_status": "ready", "is_mock": False,
            "provider": "kakao", "queried_at": t_am.isoformat(),
            "coverage": {"region_code": "SEOUL"}, "route_candidates": cands,
        },
        summary,
    )
    init = initial_experimental_evidence(
        cands, body["observation_decision"], departure_at=t_am, step45_dir=str(synthetic_line9_dir),
    )
    selected = selected_experimental_evidence(
        cands, "c1", departure_at=t_am, citydata_decision=body["observation_decision"], step45_dir=str(synthetic_line9_dir),
    )

    # Operational recommendation remains unchanged (not activated for parity/historical),
    # while v2, initial, and selected expose the identical Alternative D crowd_decision!
    assert body["recommended_candidate_id"] is None
    for view in (body["crowd_decision"], init["crowd_decision"], selected["crowd_decision"]):
        assert view["schema_version"] == "crowd-d-v1"
        assert view["crowd_recommendation_mode"] == "historical_subway_conditional"
        assert view["selected_candidate_id"] == "c2"
        assert view["whole_route_crowding_claim"] is False
        assert view["operational_recommendation_unchanged"] is True

    assert body["crowd_decision"] == init["crowd_decision"] == selected["crowd_decision"]
    # A later selection or a different experiment clock must preserve the API view.
    reused = selected_experimental_evidence(
        cands, "c2", departure_at=t_am + timedelta(hours=10),
        citydata_decision=body["observation_decision"], step45_dir=str(synthetic_line9_dir),
        crowd_decision=body["crowd_decision"],
    )
    assert reused["crowd_decision"] == body["crowd_decision"]

    # Mock and non-Seoul routes stay safely withheld.
    mock_body = route_crowding.attach_v2_response(
        {"route_request_id": "RR_M", "route_status": "ready", "is_mock": True, "route_candidates": cands},
        None,
    )
    assert mock_body["crowd_decision"]["crowd_recommendation_mode"] == "insufficient_observation"
    assert mock_body["crowd_decision"]["is_mock"] is True
    assert mock_body["crowd_decision"]["selected_candidate_id"] is None

    busan_body = route_crowding.attach_v2_response(
        {"route_request_id": "RR_B", "route_status": "ready", "is_mock": False,
         "coverage": {"region_code": "BUSAN"}, "route_candidates": cands},
        None,
    )
    assert busan_body["crowd_decision"]["crowd_recommendation_mode"] == "insufficient_observation"
    assert busan_body["crowd_decision"]["reason"] == "unsupported_region"



def test_indirect_proxy_is_reference_only_in_four_state_decision():
    staged = {
        "crowd_recommendation_mode": "indirect_proxy_guidance",
        "selection_status": "selected",
        "recommendation_level": "indirect_proxy_guidance",
        "selected_candidate_id": "c2",
        "selection_tier": "tier3_supplementary_proxy",
        "selection_basis": ["bus_stop_historical_demand"],
        "confidence": "conditional_low",
        "recommendation_contract": {"indirect_proxy_guidance": {"candidate_id": "c2"}},
    }
    view = build_crowd_decision_view(staged)
    assert view["crowd_recommendation_mode"] == "insufficient_observation"
    assert view["selection_status"] == "withheld"
    assert view["selected_candidate_id"] is None
    assert view["indirect_proxy_guidance"]["candidate_id"] == "c2"

    tradeoff = build_crowd_decision_view({
        **staged,
        "crowd_recommendation_mode": "tradeoff_alternatives",
        "selection_status": "tradeoff_alternatives",
        "selected_candidate_id": None,
        "pareto_alternatives": [{"candidate_id": "c1"}, {"candidate_id": "c2"}],
        "recommendation_contract": {},
    })
    assert tradeoff["crowd_recommendation_mode"] == "insufficient_observation"
    assert tradeoff["pareto_alternatives"] == []
