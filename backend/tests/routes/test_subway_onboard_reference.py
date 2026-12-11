"""Official static file and fail-closed onboard reference mapping tests."""

from api.services.subway_onboard_reference import _rows, evaluate_leg, route_reference


def _leg(**overrides):
    leg = {"mode": "subway", "line": "1호선", "stops": [{"name": "서울역"}, {"name": "시청"}],
           "onboard_direction": "상선", "boarding_at": "2026-12-11T08:05:00+09:00"}
    leg.update(overrides)
    return leg


def test_official_file_loaded_with_duplicates_retained_as_ambiguous():
    rows = _rows()
    assert sum(map(len, rows.values())) == 1671
    assert len(rows[("평일", "2호선", "성수", "내선")]) > 1


def test_provided_direction_and_time_yield_only_boarding_station_historical_reference():
    result = evaluate_leg(_leg(), 0)
    assert result["status"] == "partial"
    assert result["value_pct"] > 0
    assert result["whole_leg_observed"] is False
    assert result["included_in_score"] is False
    assert result["time_slot"] == "8시00분"


def test_missing_direction_time_and_unsupported_line_fail_closed():
    assert evaluate_leg(_leg(onboard_direction=None), 0)["reason"] == "missing_verified_direction"
    assert evaluate_leg(_leg(boarding_at=None), 0)["reason"] == "missing_verified_boarding_time"
    assert evaluate_leg(_leg(line="9호선"), 0)["status"] == "unsupported"


def test_transfer_legs_are_independent_and_never_extend_ps_coverage():
    result = route_reference({"legs": [_leg(), {"mode": "walk"}, _leg(onboard_direction=None)]})
    assert [item["status"] for item in result["legs"]] == ["partial", "unmatched"]
    assert result["whole_route_observed"] is False
    assert result["external_api_calls"] == 0


def test_branch_station_and_holiday_unknown_are_not_mapped():
    branch = _leg(line="2호선", stops=[{"name": "성수"}, {"name": "시청"}], onboard_direction="내선")
    assert evaluate_leg(branch, 0)["reason"] == "ambiguous_station_name"
    assert evaluate_leg(_leg(holiday_status="unknown"), 0)["reason"] == "holiday_day_kind_unknown"
