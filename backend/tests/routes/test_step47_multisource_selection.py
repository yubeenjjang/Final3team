"""STEP 47 multi-data expansion, staged selection, and source ablation tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agents.roles.route import RouteAgent
from api.services.route_public_context import (
    initial_experimental_evidence,
    load_bus_flows,
    selected_experimental_evidence,
)
from api.services.route_step46_open_data import summarize_orgn_ct_dong_hourly
from api.services.route_step47_multisource_selection import (
    build_crowd_decision_view,
    compare_subway_exposure,
    evaluate_sdot_walk_proxy,
    run_source_ablation,
    sdot_sensor_reliability_catalog,
    select_less_crowded_candidate,
)

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[3]
STEP45_DIR = ROOT / "output" / "open_data" / "step45"
STEP42_DIR = ROOT / "output" / "open_data" / "step42"
pytestmark = pytest.mark.skipif(
    not (STEP45_DIR / "manifest.json").exists(),
    reason="local Step 45 open-data bundle is unavailable",
)
T_AM = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
T_PM = datetime(2026, 12, 14, 19, 5, tzinfo=KST)


def test_sdot_reliability_catalog_and_unreliable_sensor_exclusion():
    cat = sdot_sensor_reliability_catalog(str(STEP45_DIR))
    assert cat["total_active_sensors"] == 110
    assert cat["reliable_sensors"] == 58
    assert cat["outside_citydata_sensors"] == 67
    assert cat["outside_citydata_reliable_sensors"] == 22
    assert cat["global_missing_hours_excluded"] == 161
    assert cat["missing_period_treated_as_zero"] is False

    # Sensor 4030 has only 2 observed hours (<1% reliability) -> must be excluded.
    walk_with_unreliable = [
        {"candidate_id": "c_bad", "duration_min": 18, "modes": ["walk"], "sdot_sensor_code": "4030"},
        {"candidate_id": "c_good", "duration_min": 20, "modes": ["walk"], "sdot_sensor_code": "4041"},
    ]
    res_bad = evaluate_sdot_walk_proxy(walk_with_unreliable, departure_at=T_PM, step45_dir=STEP45_DIR)
    assert res_bad["candidate_id"] is None
    assert res_bad["excluded"]["c_bad"] == "sdot_sensor_unreliable"
    assert res_bad["walk_coverage_upgraded"] is False

    # Two reliable outside-121 sensors -> selects lower baseline-relative intensity (4041 < 4048).
    walk_reliable = [
        {"candidate_id": "c_high", "duration_min": 18, "transfers": 0, "modes": ["walk"], "sdot_sensor_code": "4048"},
        {"candidate_id": "c_low", "duration_min": 21, "transfers": 0, "modes": ["walk"], "sdot_sensor_code": "4041"},
    ]
    sel = select_less_crowded_candidate(walk_reliable, departure_at=T_PM, step45_dir=STEP45_DIR)
    assert sel["selection_status"] == "selected"
    assert sel["selected_candidate_id"] == "c_low"
    assert sel["selection_tier"] == "tier3_supplementary_proxy"
    assert sel["selection_basis"] == ["sdot_sensor_point_proxy"]
    assert sel["signals"]["sdot_sensor_point_proxy"]["walk_coverage_upgraded"] is False

    abl = run_source_ablation(walk_reliable, departure_at=T_PM, step45_dir=STEP45_DIR)
    assert abl["ablations"]["without_sdot"]["changed"] is True
    assert abl["ablations"]["without_sdot"]["selection_status"] == "withheld"


def test_subway_multi_leg_exposure_and_transfer_integration():
    # Line 9 Local vs Express traversed-station exposure burden (weekday 08:05)
    l9_cands = [
        {"candidate_id": "c_exp", "duration_min": 20, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 14, "line": "9호선(급행)",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}]},
            {"mode": "walk", "duration_min": 2}]},
        {"candidate_id": "c_loc", "duration_min": 24, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 18, "line": "9호선(일반)",
             "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}, {"name": "노들"}]},
            {"mode": "walk", "duration_min": 2}]},
    ]
    exp = compare_subway_exposure(l9_cands, departure_at=T_AM, timing_verified=True, step45_dir=STEP45_DIR)
    assert exp["candidate_id"] == "c_loc"
    assert exp["cross_operator"] is False
    assert exp["values"]["c_loc"] < exp["values"]["c_exp"]

    # Transfer multi-leg exposure (Line 1 -> Line 4 vs Line 1 single longer)
    transfer_cands = [
        {"candidate_id": "c_transfer", "duration_min": 26, "transfers": 1, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 3},
            {"mode": "subway", "duration_min": 6, "line": "1호선",
             "stops": [{"name": "서울역"}, {"name": "시청"}]},
            {"mode": "walk", "duration_min": 3},
            {"mode": "subway", "duration_min": 12, "line": "4호선",
             "stops": [{"name": "서울역"}, {"name": "회현"}, {"name": "명동"}, {"name": "충무로"}]},
            {"mode": "walk", "duration_min": 2}]},
        {"candidate_id": "c_single", "duration_min": 24, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 3},
            {"mode": "subway", "duration_min": 19, "line": "1호선",
             "stops": [{"name": "서울역"}, {"name": "시청"}, {"name": "종각"}]},
            {"mode": "walk", "duration_min": 2}]},
    ]
    tr = compare_subway_exposure(transfer_cands, departure_at=T_AM, timing_verified=True, step45_dir=STEP45_DIR)
    assert tr["candidate_id"] == "c_transfer"
    assert tr["profiles"]["c_transfer"]["has_transfer_subway"] is True
    assert tr["profiles"]["c_transfer"]["total_subway_legs"] == 2


def test_missing_intermediate_station_never_counts_as_verified_exposure():
    candidate = {
        "candidate_id": "missing_middle", "duration_min": 24, "transfers": 0,
        "modes": ["subway"], "legs": [{
            "mode": "subway", "duration_min": 20, "line": "9호선(일반)",
            "stops": [{"name": "여의도"}, {"name": "존재하지않는역"}, {"name": "노량진"}],
        }],
    }
    result = compare_subway_exposure(
        [candidate, {**candidate, "candidate_id": "same"}],
        departure_at=T_AM, timing_verified=True, step45_dir=STEP45_DIR,
    )
    assert result["candidate_id"] is None
    assert result["excluded"]["missing_middle"] == "incomplete_subway_leg_exposure"
    assert result["profiles"] == {}


def test_cross_operator_line9_vs_q3_requires_tier_and_margin():
    cross_cands = [
        {"candidate_id": "c_l9_exp", "duration_min": 20, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 14, "line": "9호선(급행)",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}]},
            {"mode": "walk", "duration_min": 2}]},
        {"candidate_id": "c_l5", "duration_min": 23, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 17, "line": "5호선",
             "stops": [{"name": "여의도"}, {"name": "여의나루"}, {"name": "마포"}]},
            {"mode": "walk", "duration_min": 2}]},
    ]
    sel = select_less_crowded_candidate(cross_cands, departure_at=T_AM, timing_verified=True, step45_dir=STEP45_DIR)
    assert sel["selection_status"] == "selected"
    assert sel["selected_candidate_id"] == "c_l5"
    assert sel["selection_tier"] == "tier2_historical_onboard"
    sub_sig = sel["signals"]["subway_multi_leg_exposure"]
    assert sub_sig["cross_operator"] is True
    assert sub_sig["comfort_tiers"] == {"c_l9_exp": "혼잡", "c_l5": "보통"}

    # Strict margin check: if margin threshold is raised above actual gap (66.2%p), fails closed.
    strict = compare_subway_exposure(
        cross_cands, departure_at=T_AM, timing_verified=True,
        cross_operator_margin_pct=80.0, step45_dir=STEP45_DIR,
    )
    assert strict["candidate_id"] is None
    assert strict["reason"] == "cross_operator_margin_insufficient"

    abl = run_source_ablation(cross_cands, departure_at=T_AM, timing_verified=True, step45_dir=STEP45_DIR)
    assert abl["ablations"]["without_cross_operator"]["changed"] is True
    assert abl["ablations"]["without_subway_line9"]["changed"] is True
    assert abl["ablations"]["without_subway_q3"]["changed"] is True


def test_bus_dual_track_keeps_live_vehicle_and_historical_demand_separate():
    bus_flows = load_bus_flows(STEP42_DIR / "bus_boardings_202611.csv")
    cands = [
        {"candidate_id": "c_high", "duration_min": 20, "transfers": 0, "modes": ["walk", "bus"], "legs": [
            {"mode": "walk", "duration_min": 3},
            {"mode": "bus", "duration_min": 15, "line": "1711", "board_stop_id": "100000021", "board_ars_id": "01116"},
            {"mode": "walk", "duration_min": 2}]},
        {"candidate_id": "c_low", "duration_min": 23, "transfers": 0, "modes": ["walk", "bus"], "legs": [
            {"mode": "walk", "duration_min": 3},
            {"mode": "bus", "duration_min": 18, "line": "종로12", "board_stop_id": "100000125", "board_ars_id": "01221"},
            {"mode": "walk", "duration_min": 2}]},
    ]
    # Without live bus vehicle -> falls back cleanly to Tier 3 historical OA-12913 stop demand.
    no_live = select_less_crowded_candidate(cands, departure_at=T_PM, now=T_PM, bus_flows=bus_flows)
    assert no_live["selection_status"] == "selected"
    assert no_live["selected_candidate_id"] == "c_low"
    assert no_live["selection_tier"] == "tier3_supplementary_proxy"
    assert no_live["signals"]["bus_stop_historical_demand"]["not_vehicle_crowding"] is True

    # With live vehicle pointing to c_high (code 3 < code 5) -> Tier 1 live overrides Tier 3 historical!
    live_bus = {
        "c_high": {"kind": "live", "unit": "ordinal_crowding_code", "scope": "identified_vehicle",
                   "basis": "w1", "verified": True, "coverage": 1, "value": 3, "observed_at": T_PM.isoformat()},
        "c_low": {"kind": "live", "unit": "ordinal_crowding_code", "scope": "identified_vehicle",
                  "basis": "w1", "verified": True, "coverage": 1, "value": 5, "observed_at": T_PM.isoformat()},
    }
    with_live = select_less_crowded_candidate(
        cands, departure_at=T_PM, now=T_PM, live_bus_evidence=live_bus, bus_flows=bus_flows
    )
    assert with_live["selected_candidate_id"] == "c_high"
    assert with_live["selection_tier"] == "tier1_live_primary"
    assert with_live["selection_basis"] == ["bus_vehicle_live"]


def test_orgn_ct_overflow_masking_guard_and_reference_only_boundary():
    # Yeouido (11560540) on 2026-12-07 14:00 has '#####.####' overflow masking for 11000!
    ov = summarize_orgn_ct_dong_hourly([STEP45_DIR / "250_ORGN_CT_20261207.zip"], dong_code="11560540", hour=14)
    assert ov["is_250m_grid"] is False
    assert ov["has_total_overflow_masking"] is True
    assert ov["overflow_masked_rows"] >= 1
    assert ov["status"] == "overflow_masked_partial"

    sel = select_less_crowded_candidate(
        [{"candidate_id": "a", "duration_min": 20}, {"candidate_id": "b", "duration_min": 22}],
        departure_at=T_PM,
        orgn_ct_context={"a": ov},
    )
    assert sel["selection_status"] == "withheld"
    assert sel["references"]["a"]["orgn_ct_dong_origin"] == "overflow_masked_partial_reference_only"


def test_tradeoff_closure_and_api_agent_integration():
    cands = [
        {"candidate_id": "a", "duration_min": 25, "transfers": 1, "modes": ["walk", "bus"], "legs": [{"mode": "bus", "duration_min": 20}]},
        {"candidate_id": "b", "duration_min": 28, "transfers": 0, "modes": ["walk", "bus"], "legs": [{"mode": "bus", "duration_min": 23}]},
    ]
    live_bus = {
        "a": {"kind": "live", "unit": "ordinal_crowding_code", "scope": "identified_vehicle",
              "basis": "w1", "verified": True, "coverage": 1, "value": 5, "observed_at": T_PM.isoformat()},
        "b": {"kind": "live", "unit": "ordinal_crowding_code", "scope": "identified_vehicle",
              "basis": "w1", "verified": True, "coverage": 1, "value": 3, "observed_at": T_PM.isoformat()},
    }
    tradeoff = select_less_crowded_candidate(
        cands, departure_at=T_PM, now=T_PM,
        citydata_decision={"scope": "observed_segments", "candidate_id": "a", "message": "P 우위"},
        live_bus_evidence=live_bus,
    )
    assert tradeoff["selection_status"] == "tradeoff_alternatives"
    assert tradeoff["selected_candidate_id"] is None
    assert len(tradeoff["pareto_alternatives"]) == 2

    # Verified active closure excludes 'b' while stale incident does not.
    closure = [{"candidate_id": "b", "status": "closure", "verified": True,
                "exact_route_match": True, "direction_match": True, "source": "UTIC",
                "start": (T_PM - timedelta(minutes=5)).isoformat(),
                "end": (T_PM + timedelta(minutes=20)).isoformat(),
                "observed_at": (T_PM - timedelta(seconds=30)).isoformat()}]
    closed = select_less_crowded_candidate(cands, departure_at=T_PM, now=T_PM, incidents=closure, live_bus_evidence=live_bus)
    assert closed["excluded_closures"] == {"b": "verified_active_closure"}
    assert closed["feasible_cohort"] == ["a"]

    # Initial & selected evidence expose staged_selection while preserving ops recommendation.
    init = initial_experimental_evidence(cands, departure_at=T_PM, step45_dir=str(STEP45_DIR))
    assert "staged_selection" in init and init["whole_route_crowding_claim"] is False
    sel = selected_experimental_evidence(cands, "a", step45_dir=str(STEP45_DIR))
    assert "staged_selection" in sel and sel["operational_recommendation_unchanged"] is True

    # Legacy partial experimental evidence must not become a recommendation.
    data = {
        "route_request_id": "RR47", "route_status": "ready", "completed_valid_route": True,
        "provider": "tmap", "route_candidates": [{"candidate_id": "a"}, {"candidate_id": "b"}],
        "multisource_initial_experiment": {
            "scope": "withheld",
            "staged_selection": {"selection_status": "selected", "selected_candidate_id": "b",
                                 "selection_tier": "tier3_supplementary_proxy",
                                 "selection_basis": ["sdot_sensor_point_proxy"]},
        },
    }
    legacy = RouteAgent._interpret({"ok": True, "data": data}, "request_return_route")
    assert legacy.outcome == "answered"
    assert "2번 경로" not in legacy.answer
    assert "multisource_initial_experiment" in legacy.evidence

    # Canonical alternatives take precedence over contradictory legacy metadata.
    decision = build_crowd_decision_view(tradeoff)
    canonical = RouteAgent._interpret(
        {"ok": True, "data": {**data, "crowd_decision": decision}}, "request_return_route"
    )
    assert canonical.evidence["crowd_decision"] == decision
    assert "1번 · 2번" in canonical.answer
    assert "단일 혼잡 적음 추천은 보류" in canonical.answer
    assert "조건부 우위" not in canonical.answer

    historical = {
        **decision, "crowd_recommendation_mode": "historical_subway_conditional",
        "selection_status": "selected", "selected_candidate_id": "a",
    }
    selected = RouteAgent._interpret(
        {"ok": True, "data": {**data, "crowd_decision": historical}}, "request_return_route"
    )
    assert "1번 경로가 조건부 우위" in selected.answer
    assert "현재 열차나 전체 경로 혼잡 추천은 아닙니다" in selected.answer
