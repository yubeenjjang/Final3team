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
    assert evaluate_leg(_leg(onboard_direction=None), 0)["direction"] == "상선"
    assert len(evaluate_leg(_leg(boarding_at=None), 0)["profiles"]) == 3
    assert evaluate_leg(_leg(line="9호선"), 0)["status"] == "unsupported"


def test_transfer_legs_are_independent_and_never_extend_ps_coverage():
    result = route_reference({"legs": [_leg(), {"mode": "walk"}, _leg(line="2호선", onboard_direction=None)]})
    assert [item["status"] for item in result["legs"]] == ["partial", "unmatched"]
    assert result["whole_route_observed"] is False
    assert result["external_api_calls"] == 0


def test_branch_station_and_holiday_unknown_are_not_mapped():
    branch = _leg(line="2호선", stops=[{"name": "성수"}, {"name": "시청"}], onboard_direction="내선")
    assert evaluate_leg(branch, 0)["reason"] == "ambiguous_station_name"
    assert evaluate_leg(_leg(holiday_status="unknown"), 0)["reason"] == "holiday_day_kind_unknown"


def test_explicit_line_direction_and_bounded_boarding_window():
    leg = _leg(line="수도권 1호선(상선)", onboard_direction=None, boarding_at=None,
               boarding_window_start="2026-12-11T08:01:00+09:00",
               boarding_window_end="2026-12-11T08:29:59+09:00")
    result = evaluate_leg(leg, 0)
    assert result["time_basis"] == "bounded_boarding_window"
    assert result["value_pct"] == evaluate_leg(_leg(), 0)["value_pct"]
    assert evaluate_leg({**leg, "onboard_direction": "하선"}, 0)["reason"] == "conflicting_direction"
    assert [s["time_slot"] for s in evaluate_leg({**leg, "boarding_window_end": "2026-12-11T08:30:00+09:00"}, 0)["slots"]] == ["8시00분", "8시30분"]
    assert evaluate_leg({**leg, "line": "1호선"}, 0)["direction_basis"] == "official_station_order_20250930"


def test_verified_service_day_displays_all_slots_when_boarding_time_is_unknown():
    result = evaluate_leg(_leg(boarding_at=None, service_day_kind="일요일"), 0)
    assert result["time_basis"] == "day_profile"
    assert result["value_pct"] is None
    assert len(result["slots"]) == 39
    assert any(slot["value_pct"] is None for slot in result["slots"])


def test_order_must_be_contiguous_and_keep_one_direction():
    for names in [("서울역", "종각"), ("서울역", "시청", "서울역")]:
        result = evaluate_leg(_leg(onboard_direction=None, stops=[{"name": name} for name in names]), 0)
        assert result["status"] == "unmatched"


def test_only_official_full_station_names_share_their_verified_code():
    def profile(names):
        return evaluate_leg(_leg(line="4호선", onboard_direction=None, boarding_at=None,
                                 stops=[{"name": name} for name in names]), 0)

    result = profile(["서울역", "회현(남대문시장)", "명동", "충무로"])
    assert result == profile(["서울역", "회현", "명동", "충무로"])
    assert result["direction"] == "상선" and len(result["profiles"]) == 3
    assert profile(["동작(현충원)", "이촌(국립중앙박물관)"])["board_station"] == "동작"
    for stops in (["서울역", "회현(미확인)"], ["서울역", "명동"], ["회현", "회현(남대문시장)"]):
        assert profile(stops)["status"] == "unmatched"


def test_new_direction_pairs_are_reversible_and_link_to_all_three_profiles():
    from api.services.subway_onboard_reference import _direction_pairs
    pairs = _direction_pairs()
    for line, expected in (("5호선", 100), ("7호선", 78)):
        edges = [(a,b,d) for (l,a,b),d in pairs.items() if l == line]
        assert len(edges) == expected
        for a,b,d in edges:
            assert pairs[line,b,a] != d
            leg = {"line":line, "stops":[{"name":a},{"name":b}]}
            result = evaluate_leg(leg,0)
            assert result["direction"] == d and len(result["profiles"]) == 3


def test_new_direction_inference_preserves_aliases_and_rejects_gaps():
    for line,names,d in [
        ("5호선", ["광화문(세종문화회관)", "종로3가"], "하선"),
        ("7호선", ["군자(능동)", "어린이대공원(세종대)"], "하선"),
        ("7호선", ["어린이대공원", "군자"], "상선"),
        ("5호선", ["광화문", "왕십리"], None),
        ("5호선", ["강동", "둔촌동"], None),
        ("7호선", ["건대입구", "자양"], None),
        ("2호선", ["시청", "을지로입구"], None),
        ("6호선", ["응암", "역촌"], None),
    ]:
        leg = {"line":line,"stops":[{"name":n} for n in names]}
        assert evaluate_leg(leg, 0).get("direction") == d


def test_line5_diagnostics_never_turn_an_unverified_sequence_into_direction():
    cases = {
        ("광화문", "을지로4가"): "intermediate_stops_not_in_array",
        ("광화문", "종로삼가"): "unmatched_station_label",
        ("광화문", "종로3가", "서대문"): "inconsistent_stop_order",
        ("강동", "둔촌동"): "unverified_adjacency_or_branch",
        ("광화문", "종로3가", "광화문", "서대문"): "repeated_stop",
    }
    for stops, reason in cases.items():
        result = evaluate_leg({"line": "5호선", "stops": [{"name": name} for name in stops]}, 0)
        assert result["reason"] == "missing_verified_direction"
        assert result["direction_detail"] == reason
        assert "direction" not in result


def test_verified_station_ids_allow_unique_linear_reachability_only():
    from api.services.metro_station_access import load_stations
    stations = load_stations()
    def station(line, prefix):
        return next(row for row in stations if row["line"] == line and row["name"].startswith(prefix))
    board, alight = station("5호선", "광화문"), station("5호선", "왕십리")
    def stop(row, verified=True):
        return {"name": row["name"], "station_id": row["station_id"],
                "station_id_verified": verified}
    leg = {"line": "5호선", "stops": [stop(board), stop(alight)]}
    linked = evaluate_leg(leg, 0)
    assert linked["direction"] == "하선"
    assert linked["direction_basis"] == "official_unique_reachability_20250930"
    assert linked["direction_detail"] == "verified_skipped_stops"
    assert linked["board_station"] == "광화문"
    assert evaluate_leg({**leg, "stops": [stop(board, False), stop(alight)]}, 0)["reason"] == "missing_verified_direction"
    branch = station("5호선", "강동")
    assert "direction" not in evaluate_leg(
        {**leg, "stops": [stop(board), stop(branch)]}, 0)
    for line, first, last in (("2호선", "시청", "성수"), ("6호선", "응암", "역촌")):
        route = {"line": line, "stops": [stop(station(line, first)), stop(station(line, last))]}
        assert "direction" not in evaluate_leg(route, 0)


def test_kakao_binding_passes_only_coordinate_verified_station_ids():
    from api.services.metro_station_access import load_stations
    from api.services.route_step49_kakao_adapter import _enrich_subway_leg
    stations = load_stations()
    board = next(row for row in stations if row["line"] == "5호선" and row["name"].startswith("광화문"))
    alight = next(row for row in stations if row["line"] == "5호선" and row["name"].startswith("왕십리"))
    leg = {"mode": "subway", "line": "5호선",
           "stops": [{"name": "광화문"}, {"name": "왕십리"}],
           "path": [[board["lat"], board["lng"]], [alight["lat"], alight["lng"]]]}
    enriched, meta = _enrich_subway_leg(leg, 0, step45_dir=None)
    assert meta["status"] == "linked"
    assert meta["direction_basis"] == "official_unique_reachability_20250930"
    assert [row["station_id"] for row in enriched["stops"]] == [board["station_id"], alight["station_id"]]
    assert all(row["station_id_verified"] for row in enriched["stops"])
    assert "station_id" not in leg["stops"][0]
    direct = evaluate_leg(leg, 0)
    assert direct["direction"] == "하선"
    assert direct["direction_basis"] == "official_unique_reachability_20250930"
    assert "station_id" not in leg["stops"][0]
    assert "direction" not in evaluate_leg({**leg, "path": []}, 0)


def test_direction_context_does_not_promote_unmatched_leg():
    leg = {"mode": "subway", "line": "2호선", "stops": [{"name": "시청"}, {"name": "강남"}]}
    ref = route_reference({"legs": [leg]})
    item = ref["legs"][0]
    assert ref["status"] == "unobserved" and not ref["included_in_score"]
    assert "direction" not in item and item["value_pct"] is None
    assert [row["direction"] for row in item["station_directions"]] == ["내선", "외선"]
    assert all(len(row["profiles"]) == 3 for row in item["station_directions"])
    for name in ("성수", "없는역"):
        leg["stops"][0]["name"] = name
        assert "station_directions" not in evaluate_leg(leg, 0)


def test_master_code_alias_unlocks_context_but_not_direction():
    leg = {"line": "2호선", "stops": [{"name": "시청"}, {"name": "잠실(송파구청)"}]}
    result = evaluate_leg(leg, 0)
    assert result["status"] == "unmatched" and "direction" not in result
    assert len(result["station_directions"]) == 2
    leg["stops"][1]["name"] = "잠실(임의명)"
    assert "station_directions" not in evaluate_leg(leg, 0)


def test_underground_sinchon_alias_is_line_specific_and_not_direction():
    from api.services.subway_onboard_reference import _station_names
    stops = [{"name": "신촌"}, {"name": "시청"}]
    assert _station_names("경의중앙선", stops)[0] == "신촌"
    item = evaluate_leg(dict(line="2호선", stops=stops), 0)
    assert item["board_station"] == "신촌(지하)" and "direction" not in item
    assert len(item["station_directions"]) == 2 and item["included_in_score"] is False


def test_first_boarding_comparison_manual_automatic_and_exclusions():
    from api.services.subway_onboard_reference import selected_reference
    a = dict(candidate_id="a", duration_min=30, transfers=1, legs=[_leg()])
    b = dict(candidate_id="b", duration_min=34, transfers=0, legs=[
        _leg(stops=[{"name":"시청"},{"name":"종각"}])])
    c = dict(a, candidate_id="c", legs=[_leg(line="9호선"), _leg()])
    def compare():
        return selected_reference(a, [a,b,c])["comparison"]
    result = compare()
    assert result["automatic"] == "평일 8시00분"
    assert result["options"][0]["values"] == {"a":76.6,"b":61.8}
    assert result["options"][0]["lowest"] == ["b"]
    assert result["rows"][1]["extra_min"] == 4 and result["rows"][2]["reason"]
    b["legs"][0]["boarding_at"] = "2026-12-11T08:35:00+09:00"
    assert not compare()["options"]
    b["legs"][0]["boarding_at"] = None
    assert compare()["automatic"] is None
    b["legs"] = a["legs"]
    assert not compare()["options"][0]["lowest"]
