from datetime import datetime, timedelta, timezone

from api.services.route_public_context import evaluate_context, load_bus_flows, load_station_flows


NOW = datetime(2026, 12, 14, 20, tzinfo=timezone(timedelta(hours=9)))
ROUTES = [
    {"candidate_id": "a", "duration_min": 30, "transfers": 1, "modes": ["walk", "subway"]},
    {"candidate_id": "b", "duration_min": 34, "transfers": 0, "modes": ["walk", "subway", "bus"]},
    {"candidate_id": "c", "duration_min": 38, "transfers": 1, "modes": ["walk", "bus"]},
]


def subway(value):
    return {"kind": "historical", "unit": "percent_capacity", "scope": "boarding_station",
            "basis": "weekday_20_2026q3", "verified": True, "coverage": 1, "value": value}


def bus(value, observed=None):
    return {"kind": "live", "unit": "ordinal_crowding_code", "scope": "identified_vehicle",
            "basis": "same_vehicle_window", "verified": True, "coverage": 1, "value": value,
            "observed_at": (observed or NOW).isoformat()}


def incident(cid, *, status="closure", verified=True, exact=True, observed=None):
    return {"candidate_id": cid, "status": status, "verified": verified,
            "exact_route_match": exact, "direction_match": True, "source": "synthetic_official",
            "start": (NOW-timedelta(minutes=5)).isoformat(),
            "end": (NOW+timedelta(minutes=5)).isoformat(),
            "observed_at": (observed or NOW).isoformat()}


def test_modes_and_situations_change_only_supported_scoped_proposals():
    evidence = {"a": {"subway_boarding": subway(80), "bus_vehicle": bus(3)},
                "b": {"subway_boarding": subway(60), "bus_vehicle": bus(4)},
                "c": {"bus_vehicle": bus(3), "topis_road": {"status": "reference"}}}
    baseline = evaluate_context(ROUTES, evidence, [], now=NOW)
    assert baseline["proposals"]["subway_boarding"]["candidate_id"] == "b"
    assert baseline["proposals"]["bus_vehicle"]["candidate_id"] == "c"
    assert baseline["applicability"]["a"]["bus_vehicle"] == "not_applicable"
    assert baseline["event_states"]["b"] == "unknown"
    assert baseline["whole_route_candidate_id"] is None

    closed = evaluate_context(ROUTES, evidence, [incident("b")], now=NOW)
    assert closed["excluded"] == {"b": "verified_active_closure"}
    assert closed["proposals"]["subway_boarding"]["candidate_id"] is None
    assert closed["proposals"]["bus_vehicle"]["candidate_id"] is None
    assert closed["costs"]["c"]["extra_minutes"] == 8

    nearby = evaluate_context(ROUTES, evidence, [incident("b", exact=False)], now=NOW)
    assert not nearby["excluded"] and nearby["proposals"]["subway_boarding"]["candidate_id"] == "b"
    stale = evaluate_context(ROUTES, evidence, [incident("b", observed=NOW-timedelta(minutes=3))], now=NOW)
    assert not stale["excluded"]


def test_missing_and_stale_are_not_clear_or_zero_crowding():
    evidence = {"b": {"bus_vehicle": bus(5, NOW-timedelta(minutes=3))},
                "c": {"bus_vehicle": {**bus(4), "status": "timeout"}}}
    result = evaluate_context(ROUTES, evidence, [], now=NOW)
    assert result["proposals"]["bus_vehicle"]["candidate_id"] is None
    assert result["applicability"]["b"]["bus_vehicle"] == "stale"
    assert result["applicability"]["c"]["bus_vehicle"] == "timeout"


def test_historical_gate_demand_requires_same_station_and_explicit_time_basis():
    values = {"a": {"station_key": "1:서울역", "day_kind": "weekday", "source": "OA-12921_20251231",
                    "measure": "boarding", "time_basis": "user_selected", "days": 261, "mean_count": 662},
              "b": {"station_key": "1:서울역", "day_kind": "weekday", "source": "OA-12921_20251231",
                    "measure": "boarding", "time_basis": "user_selected", "days": 261, "mean_count": 572}}
    result = evaluate_context(ROUTES, {}, [], now=NOW, flow_choices=values)
    assert result["historical_station_demand"]["candidate_id"] == "b"
    values["b"]["station_key"] = "4:서울역"
    assert evaluate_context(ROUTES, {}, [], now=NOW, flow_choices=values)["historical_station_demand"]["candidate_id"] is None


def test_public_file_normalization_rejects_duplicate_bus_occurrences(tmp_path):
    import csv
    path = tmp_path / "bus.csv"
    columns = ["사용년월", "노선번호", "표준버스정류장ID", "버스정류장ARS번호", "역명",
               "00시승차총승객수", "00시하차총승객수"]
    row = dict.fromkeys(columns, "")
    row.update(사용년월="202611", 노선번호="N37", 표준버스정류장ID="1001",
               버스정류장ARS번호="001", 역명="정류장(01)",
               **{"00시승차총승객수": "0", "00시하차총승객수": "5"})
    with path.open("w", encoding="cp949", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerow(row)
    assert load_bus_flows(path)[("202611", "N37", "1001", "001", "정류장(01)")]["slots"]["00_승차"] == 0
    with path.open("a", encoding="cp949", newline="") as f:
        csv.DictWriter(f, fieldnames=columns).writerow(row)
    import pytest
    with pytest.raises(ValueError, match="ambiguous_bus_stop_occurrence"):
        load_bus_flows(path)


def test_station_flow_daily_averages_do_not_become_live_crowding(tmp_path):
    import csv
    path = tmp_path / "metro.csv"
    columns = ["수송일자", "호선", "역명", "승하차구분", "20-21시간대"]
    with path.open("w", encoding="cp949", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerow(dict(zip(columns, ["2025-01-01", "1호선", "서울역", "승차", "100"])))
        writer.writerow(dict(zip(columns, ["2025-01-02", "1호선", "서울역", "승차", "200"])))
    result = load_station_flows(path)[("1호선", "서울역", "weekday", "승차", "20-21시간대")]
    assert result["mean_count"] == 150 and result["days"] == 2
    assert result["kind"] == "historical"
