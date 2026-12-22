"""STEP 46 real open-data validation and Line 9 conditional route selection tests."""

from __future__ import annotations

import json

import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api.services.route_multisource_experiment import (
    compare_candidates,
    compare_historical_day_ranges,
)
from api.services.route_public_context import (
    initial_experimental_evidence,
    selected_experimental_evidence,
)
from api.services.route_step46_open_data import (
    LINE9_PRIORITY_FILENAME,
    LINE9_SOURCE,
    audit_orgn_ct_zip,
    audit_sdot_bundle,
    evaluate_line9_leg,
    load_line9_2026,
    nearby_sdot_sensors,
    sdot_same_sensor_time_choice,
    sdot_sensor_time_profile,
    step46_open_data_status,
    summarize_orgn_ct_dong_hourly,
)
from api.services.route_time_demand_experiment import (
    compare_total_duration_bounds,
    compare_windowed_onboard,
)

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[3]
STEP45_DIR = ROOT / "output" / "open_data" / "step45"
pytestmark = pytest.mark.skipif(
    not (STEP45_DIR / "manifest.json").exists(),
    reason="local Step 45 open-data bundle is unavailable",
)


def test_step45_manifest_and_git_exclusion_cover_all_15_files():
    manifest = json.loads((STEP45_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["total_files"] == 15
    assert manifest["authenticated_api_calls"] == 0
    assert len(manifest["files"]) == 15
    for entry in manifest["files"]:
        assert len(entry["sha256"]) == 64
        assert (STEP45_DIR / entry["file"]).stat().st_size == entry["bytes"]
    ignore_text = (STEP45_DIR / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("*.csv", "*.xlsx", "*.zip"):
        assert pattern in ignore_text


def test_line9_2026_workbook_separates_local_express_and_direction():
    data = load_line9_2026(str(STEP45_DIR / LINE9_PRIORITY_FILENAME))
    assert data["source"] == LINE9_SOURCE
    assert len(data["local_order"]) == 38
    assert len(data["express_order"]) == 16
    assert len(data["tables"]) == 8

    # Weekday 08:00 upbound at 여의도: local (77.1%) vs express (162.5%)
    local_up = evaluate_line9_leg({
        "mode": "subway", "line": "9호선(일반)",
        "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    express_up = evaluate_line9_leg({
        "mode": "subway", "line": "9호선(급행)",
        "stops": [{"name": "여의도"}, {"name": "노량진"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    express_down = evaluate_line9_leg({
        "mode": "subway", "line": "9호선(급행)",
        "stops": [{"name": "고속터미널"}, {"name": "동작"}, {"name": "노량진"}],
        "boarding_at": "2026-12-14T18:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)

    assert local_up["status"] == "partial"
    assert local_up["direction"] == "상선" and local_up["train_type"] == "일반"
    assert express_up["status"] == "partial"
    assert express_up["direction"] == "상선" and express_up["train_type"] == "급행"
    assert local_up["value_pct"] < express_up["value_pct"]
    assert local_up["value_pct"] == 77.08 and express_up["value_pct"] == 162.52
    assert express_down["direction"] == "하선" and express_down["train_type"] == "급행"
    assert express_down["value_pct"] == 175.54

    # Stop-based inference: non-express stop implies 일반; skipped local stops imply 급행.
    inferred_local = evaluate_line9_leg({
        "mode": "subway", "line": "9호선",
        "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    assert inferred_local["train_type"] == "일반"
    assert inferred_local["train_type_basis"] == "non_express_stop_present"

    inferred_express = evaluate_line9_leg({
        "mode": "subway", "line": "9호선",
        "stops": [{"name": "여의도"}, {"name": "노량진"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    assert inferred_express["train_type"] == "급행"
    assert inferred_express["train_type_basis"] == "skipped_local_stops"


def test_line9_ambiguous_or_conflicting_inputs_fail_closed():
    # Only two non-adjacent express stops without label or intermediate stops -> ambiguous!
    ambiguous = evaluate_line9_leg({
        "mode": "subway", "line": "9호선",
        "stops": [{"name": "여의도"}, {"name": "고속터미널"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    assert ambiguous["status"] == "unmatched"
    assert ambiguous["reason"] == "line9_train_type_ambiguous"

    # Express label with a local-only station -> conflicting!
    conflict_type = evaluate_line9_leg({
        "mode": "subway", "line": "9호선(급행)",
        "stops": [{"name": "여의도"}, {"name": "샛강"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    assert conflict_type["status"] == "unmatched"
    assert conflict_type["reason"] == "conflicting_train_type_non_express_stop"

    # Conflicting direction -> fail closed!
    conflict_dir = evaluate_line9_leg({
        "mode": "subway", "line": "9호선(일반)", "onboard_direction": "하선",
        "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}],
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    assert conflict_dir["status"] == "unmatched"
    assert conflict_dir["reason"] == "conflicting_direction"

    # Terminal station in travel direction has 0.0 -> missing, not 0% crowding.
    terminal = evaluate_line9_leg({
        "mode": "subway", "line": "9호선(일반)",
        "stops": [{"name": "중앙보훈병원"}, {"name": "둔촌오륜"}],
        "onboard_direction": "상선",
        "boarding_at": "2026-12-14T08:05:00+09:00",
    }, 0, data_dir=STEP45_DIR)
    assert terminal["status"] == "unmatched"


def test_line9_local_vs_express_conditional_selection_in_step41_to_45_pipeline():
    candidates = [
        {"candidate_id": "c_express", "duration_min": 20, "transfers": 0, "legs": [
            {"mode": "subway", "duration_min": 14, "line": "9호선(급행)",
             "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}]}]},
        {"candidate_id": "c_local", "duration_min": 24, "transfers": 0, "legs": [
            {"mode": "subway", "duration_min": 18, "line": "9호선(일반)",
             "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}, {"name": "노들"}]}]},
    ]
    # STEP 43 windowed onboard comparison (exact 08:00 weekday verified window)
    t_morning = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
    windowed = compare_windowed_onboard(
        candidates, departure_at=t_morning, timing_verified=True, step45_dir=str(STEP45_DIR)
    )
    assert windowed["proposal"]["candidate_id"] == "c_local"
    assert windowed["proposal"]["values"] == {"c_express": 162.52, "c_local": 77.08}
    assert windowed["ranges"]["c_express"]["train_type"] == "급행"
    assert windowed["ranges"]["c_local"]["train_type"] == "일반"
    assert windowed["whole_route_candidate_id"] is None

    # Holiday evening festival return (여의도 20:05 휴일): local 26.21% < express 42.73%
    t_holiday_evening = datetime(2026, 12, 12, 20, 5, tzinfo=KST)
    holiday_initial = initial_experimental_evidence(
        candidates, departure_at=t_holiday_evening, step45_dir=str(STEP45_DIR)
    )
    assert holiday_initial["experimental_candidate_id"] == "c_local"
    assert holiday_initial["source_period"] == "2026_07_line9"
    assert holiday_initial["historical_window"]["ranges"]["c_local"]["day_kind"] == "휴일"
    assert holiday_initial["historical_window"]["ranges"]["c_local"]["max"] < (
        holiday_initial["historical_window"]["ranges"]["c_express"]["min"]
    )

    # STEP 45 initial response comparison using total duration upper bound window
    bounds = compare_total_duration_bounds(
        candidates, departure_at=t_morning, step45_dir=str(STEP45_DIR)
    )
    assert bounds["candidate_id"] == "c_local"
    assert bounds["source"] == LINE9_SOURCE

    initial = initial_experimental_evidence(
        candidates, departure_at=t_morning, step45_dir=str(STEP45_DIR)
    )
    assert initial["experimental_candidate_id"] == "c_local"
    assert initial["scope"] == "historical_first_boarding_only"
    assert initial["source_period"] == "2026_07_line9"
    assert initial["line9_train_types"] == {"c_express": "급행", "c_local": "일반"}
    assert initial["costs"]["c_local"]["extra_minutes"] == 4
    assert initial["whole_route_crowding_claim"] is False

    # Live CityData conflict must withhold historical proposal
    conflict = initial_experimental_evidence(
        candidates,
        {"scope": "observed_segments", "candidate_id": "c_express"},
        departure_at=t_morning,
        step45_dir=str(STEP45_DIR),
    )
    assert conflict["experimental_candidate_id"] is None
    assert conflict["reason"] == "live_historical_conflict"

    # Cross-operator safety: 1호선 (Q3) vs 9호선 (2026) must fail closed
    mixed = [
        {"candidate_id": "m1", "duration_min": 20, "transfers": 0, "legs": [
            {"mode": "subway", "duration_min": 10, "line": "1호선",
             "stops": [{"name": "서울역"}, {"name": "시청"}]}]},
        candidates[1],
    ]
    mixed_bounds = compare_total_duration_bounds(
        mixed, departure_at=t_morning, step45_dir=str(STEP45_DIR)
    )
    assert mixed_bounds["candidate_id"] is None
    assert mixed_bounds["reason"] == "different_day_or_source"
    mixed_day = compare_historical_day_ranges(mixed, step45_dir=str(STEP45_DIR))
    assert mixed_day["candidate_id"] is None


def test_sdot_validates_column_mismatch_missing_period_and_reference_boundary():
    audit = audit_sdot_bundle(STEP45_DIR)
    assert audit["any_header_data_mismatch"] is True
    assert audit["total_rejected_rows"] == 0
    assert audit["unique_sensors"] == 110
    assert audit["matched_location_sensors"] == 110
    assert audit["unmatched_location_sensors"] == []
    assert audit["missing_full_dates"] == [
        "2026-11-18", "2026-11-19", "2026-11-20",
        "2026-11-21", "2026-11-22", "2026-11-23",
    ]
    assert audit["missing_hours_count"] == 161
    assert audit["reference_only"] is True
    assert audit["walk_coverage_upgraded"] is False

    # Same-sensor historical time choice works; cross-sensor comparison fails closed
    p_noon = sdot_sensor_time_profile(sensor_code="2993", day_kind="weekday", hour=12, data_dir=STEP45_DIR)
    p_late = sdot_sensor_time_profile(sensor_code="2993", day_kind="weekday", hour=22, data_dir=STEP45_DIR)
    p_other = sdot_sensor_time_profile(sensor_code="2995", day_kind="weekday", hour=12, data_dir=STEP45_DIR)
    assert p_noon["status"] == "historical_sensor_reference"
    assert p_noon["missing_period_detected"] is True
    assert p_noon["walk_coverage_upgraded"] is False

    same = sdot_same_sensor_time_choice({"h12": p_noon, "h22": p_late})
    assert same["candidate_id"] in ("h12", "h22")
    assert same["reference_only"] is True
    assert same["whole_route_crowding"] is False

    cross = sdot_same_sensor_time_choice({"a": p_noon, "b": p_other})
    assert cross["candidate_id"] is None
    assert cross["reason"] == "different_sensor_or_day_kind"

    near = nearby_sdot_sensors([(37.6399, 127.0360)], radius_m=100.0)
    assert any(item["sensor_code"] == "2993" and item["walk_coverage_upgraded"] is False for item in near)


def test_orgn_ct_is_explicitly_distinguished_from_250m_grid():
    zip_path = STEP45_DIR / "250_ORGN_CT_20261206.zip"
    audit = audit_orgn_ct_zip(zip_path, max_rows=2000)
    assert audit["is_250m_grid"] is False
    assert audit["has_grid_id_column"] is False
    assert audit["spatial_unit"] == "administrative_dong_origin_residence"
    assert audit["distinguished_from"] == "OA-22850_250m_grid"
    assert audit["cannot_substitute_for_250m_grid"] is True
    assert audit["header_column_count"] == 35
    assert audit["has_trailing_extra_column"] is True
    assert audit["masked_star_cells"] > 0
    assert audit["reference_only"] is True

    summary = summarize_orgn_ct_dong_hourly([zip_path], dong_code="11110515", hour=0)
    assert summary["status"] == "historical_dong_origin_reference"
    assert summary["is_250m_grid"] is False
    assert summary["reference_only"] is True
    assert summary["matched_rows"] > 0
    assert summary["date_hour_totals"]["20261206_00"] > 0

    # ORGN_CT in compare_candidates must remain reference_only and never create a proposal
    compared = compare_candidates(
        [{"candidate_id": "a", "duration_min": 20}, {"candidate_id": "b", "duration_min": 22}],
        {"a": {"orgn_ct_dong_origin": summary}, "b": {}},
    )
    assert compared["references"]["a"]["orgn_ct_dong_origin"] == "reference_only"
    assert compared["whole_route_candidate_id"] is None


def test_selected_experimental_evidence_surfaces_step46_status_without_changing_ops():
    status = step46_open_data_status(STEP45_DIR)
    assert status["installed"] is True
    assert status["line9_2026"]["status"] == "available"
    assert status["sdot_people"]["file_count"] == 5
    assert status["sdot_people"]["walk_coverage_upgraded"] is False
    assert status["orgn_ct_dong_origin"]["file_count"] == 5
    assert status["orgn_ct_dong_origin"]["is_250m_grid"] is False

    selected = selected_experimental_evidence(
        [{"candidate_id": "c1", "duration_min": 20, "legs": []}],
        "c1",
        step45_dir=str(STEP45_DIR),
    )
    assert selected["operational_recommendation_unchanged"] is True
    assert selected["step46_open_data"]["orgn_ct_dong_origin"]["is_250m_grid"] is False
    assert selected["step46_open_data"]["line9_2026"]["status"] == "available"


def test_route_agent_renders_line9_2026_period_label():
    from agents.roles.route import RouteAgent

    data = {
        "route_request_id": "RR99",
        "route_status": "ready",
        "completed_valid_route": True,
        "provider": "mock",
        "route_candidates": [{"candidate_id": "c_express"}, {"candidate_id": "c_local"}],
        "multisource_initial_experiment": {
            "experimental_candidate_id": "c_local",
            "scope": "historical_first_boarding_only",
            "source_period": "2026_07_line9",
        },
    }
    result = RouteAgent._interpret({"ok": True, "data": data}, "request_return_route")
    assert "2번 경로" in result.answer
    assert "2026년 7월 9호선 첫 승차역(일반·급행/방향 구분)" in result.answer
    assert "전체 경로 혼잡 추천은 아닙니다" in result.answer
