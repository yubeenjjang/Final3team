from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api.services.route_public_context import load_bus_flows, load_station_flows
from api.services.route_time_demand_experiment import (
    boarding_windows, onboard_for_windows, station_demand, bus_stop_demand,
    historical_time_choice, compare_windowed_onboard, compare_total_duration_bounds,
)


KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[3]


def test_boarding_window_and_transfer_fail_closed():
    candidate = {"legs": [
        {"mode": "walk", "duration_min": 8},
        {"mode": "subway", "duration_min": 12},
        {"mode": "walk", "duration_min": 3},
        {"mode": "subway", "duration_min": 10},
    ]}
    start = datetime(2026, 12, 14, 8, 15, tzinfo=KST)
    rows = boarding_windows(candidate, departure_at=start, uncertainty_minutes=5)
    assert rows[0]["start"].startswith("2026-12-14T08:23")
    assert rows[1]["start"].startswith("2026-12-14T08:38")
    assert rows[1]["end"].startswith("2026-12-14T08:43")
    candidate["legs"][2]["duration_min"] = None
    assert boarding_windows(candidate, departure_at=start)[1]["reason"] == "preceding_duration_missing"
    assert boarding_windows(candidate, departure_at=None)[0]["reason"] == "departure_or_uncertainty_unverified"


def test_onboard_uses_existing_mapping_for_each_transfer(monkeypatch):
    seen = []
    def fake(leg, index):
        seen.append((index, leg["boarding_window_start"], leg["boarding_window_end"]))
        return {"status": "partial", "leg_index": index}
    monkeypatch.setattr("api.services.route_time_demand_experiment.evaluate_leg", fake)
    candidate = {"legs": [{"mode": "subway", "duration_min": 5},
                          {"mode": "walk", "duration_min": 2},
                          {"mode": "subway", "duration_min": 8}]}
    rows = onboard_for_windows(candidate, departure_at=datetime(2026, 12, 14, 8, tzinfo=KST))
    assert [item[0] for item in seen] == [0, 2]
    assert seen[1][1].startswith("2026-12-14T08:07")
    assert len(rows) == 2


def test_real_csv_values_are_historical_and_same_place_only():
    source = ROOT / "output/open_data/step42/metro_passengers_20251231.csv"
    if not source.is_file():
        pytest.skip("local historical metro dataset unavailable")
    station = load_station_flows(source)
    a = station_demand(station, line="1호선", station="서울역", day_kind="weekday", hour=8)
    b = station_demand(station, line="1호선", station="서울역", day_kind="weekday", hour=9)
    assert a["status"] == b["status"] == "historical"
    assert a["days"] > 0 and b["days"] > 0
    assert 0 <= a["relative_to_station_peak"] <= 1
    choice = historical_time_choice({"early": a, "later": b})
    assert choice["scope"] == "same_place_time_alternative"
    assert choice["whole_route_crowding"] is False
    other = station_demand(station, line="1호선", station="시청", day_kind="weekday", hour=8)
    assert historical_time_choice({"early": a, "other": other})["reason"] == "different_place_or_period"


def test_real_bus_csv_requires_unique_stop_identity():
    from collections import Counter
    source = ROOT / "output/open_data/step42/bus_boardings_202611.csv"
    if not source.is_file():
        pytest.skip("local historical bus dataset unavailable")
    flows = load_bus_flows(source)
    occurrences = Counter(key[1:4] for key in flows)
    key = next(key for key, row in flows.items() if occurrences[key[1:4]] == 1
               and row["slots"].get("08_승차") is not None
               and any(v and v > 0 for k, v in row["slots"].items() if k.endswith("_승차")))
    row = bus_stop_demand(flows, route=key[1], stop_id=key[2], ars_id=key[3], hour=8)
    assert row["status"] == "historical"
    assert row["unit"] == "monthly_stop_passengers"
    assert bus_stop_demand(flows, route=key[1], stop_id="unverified", ars_id=key[3], hour=8)["status"] == "ambiguous_or_unmatched"


def test_actual_q3_onboard_comparison_is_scoped_and_changes_with_time_evidence():
    routes = [
        {"candidate_id": "a", "duration_min": 20, "transfers": 0,
         "legs": [{"mode": "subway", "duration_min": 10, "line": "1호선",
                   "stops": [{"name": "서울역"}, {"name": "시청"}]}]},
        {"candidate_id": "b", "duration_min": 22, "transfers": 0,
         "legs": [{"mode": "subway", "duration_min": 10, "line": "1호선",
                   "stops": [{"name": "시청"}, {"name": "종각"}]}]},
    ]
    # Candidate structure is synthetic; 76.6/61.8 are read from the real Q3 file.
    t = datetime(2026, 12, 14, 8, tzinfo=KST)
    assert compare_windowed_onboard(routes, departure_at=t)["proposal"]["candidate_id"] is None
    result = compare_windowed_onboard(routes, departure_at=t, timing_verified=True)
    assert result["proposal"]["candidate_id"] == "b"
    assert result["proposal"]["values"] == {"a": 76.6, "b": 61.8}
    assert result["whole_route_candidate_id"] is None
    assert compare_windowed_onboard(routes, departure_at=None)["proposal"]["candidate_id"] is None
    assert compare_windowed_onboard(routes, departure_at=t, uncertainty_minutes=40,
                                    timing_verified=True)["proposal"]["candidate_id"] is None


def test_multiple_time_slots_require_strict_dominance(monkeypatch):
    def profiles(candidate, **_kwargs):
        values = [40, 45] if candidate["candidate_id"] == "a" else [55, 60]
        return [{"status": "partial", "source": "q3", "day_kind": "평일",
                 "direction": "상선", "leg_index": 0,
                 "slots": [{"time_slot": str(i), "value_pct": value}
                           for i, value in enumerate(values)]}]
    monkeypatch.setattr("api.services.route_time_demand_experiment.onboard_for_windows", profiles)
    routes = [{"candidate_id": cid, "duration_min": 20, "transfers": 0,
               "legs": [{"mode": "subway", "line": "1호선"}]} for cid in ("a", "b")]
    result = compare_windowed_onboard(routes, departure_at=datetime(2026, 12, 14, 8, tzinfo=KST),
                                      timing_verified=True)
    assert result["proposal"]["candidate_id"] is None
    assert result["robust_window_candidate_id"] == "a"
    assert compare_windowed_onboard(routes, departure_at=None)["robust_window_candidate_id"] is None


def test_total_duration_window_uses_all_possible_bins_without_point_estimate(monkeypatch):
    def fake(leg, index):
        values = [40, 42] if leg["line"] == "1호선" else [55, 60]
        assert leg["boarding_window_start"] and leg["boarding_window_end"]
        return {"status": "partial", "source": "q3", "day_kind": "평일",
                "slots": [{"time_slot": str(i), "value_pct": value} for i, value in enumerate(values)]}
    monkeypatch.setattr("api.services.subway_onboard_reference.evaluate_leg", fake)
    rows = [{"candidate_id": cid, "duration_min": duration,
             "legs": [{"mode": "subway", "line": line}]}
            for cid, duration, line in (("c1", 20, "1호선"), ("c2", 22, "2호선"))]
    result = compare_total_duration_bounds(rows, departure_at=datetime(2026, 12, 14, 20, tzinfo=KST))
    assert result["candidate_id"] == "c1"
    assert result["time_basis"] == "departure_to_provider_total_duration_estimate"
    assert compare_total_duration_bounds(rows, departure_at=None)["candidate_id"] is None
