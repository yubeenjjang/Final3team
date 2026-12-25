"""STEP 49 — Real Kakao normalization adapter, fairness contracts, and P1 safeguards."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

from agents.roles.route import RouteAgent
from api.providers.kakao import _candidate as kakao_normalize_candidate
from api.services.route_public_context import (
    initial_experimental_evidence,
    load_bus_flows,
    selected_experimental_evidence,
)
from api.services.route_step47_multisource_selection import (
    compare_subway_exposure,
    evaluate_bus_dual_track,
    evaluate_sdot_walk_proxy,
    select_less_crowded_candidate,
)
from api.services.route_step49_kakao_adapter import (
    build_request_diagnostics,
    enrich_candidates_for_selection,
)

from tests.routes.synthetic_public_data import (  # noqa: F401
    synthetic_bus_data, synthetic_line9_dir, synthetic_sdot_data,
)

KST = timezone(timedelta(hours=9))
T_AM_WEEKDAY = datetime(2026, 12, 14, 8, 5, tzinfo=KST)
T_PM_WEEKDAY = datetime(2026, 12, 14, 19, 5, tzinfo=KST)
T_AM_SATURDAY = datetime(2026, 12, 12, 8, 5, tzinfo=KST)


def _kakao_route(total_s: int, transfers: int, steps: list[dict], route_type: str = "SUBWAY") -> dict:
    return {
        "properties": {
            "type": route_type,
            "totalDistance": 6000,
            "totalTime": total_s,
            "transfers": transfers,
            "fare": {"value": 1500},
        },
        "steps": steps,
    }


def test_real_kakao_subway_and_walk_path_bind_without_invented_fields(synthetic_line9_dir):
    raw_express = _kakao_route(1200, 0, [
        {"properties": {"type": "WALK", "time": 240, "distance": 250},
         "path": {"points": [[127.0858, 37.5425], [127.0860, 37.5427]]}},
        {"properties": {"type": "SUBWAY", "time": 840, "distance": 5500,
                        "vehicles": [{"name": "수도권 9호선", "type": "급행"}],
                        "stops": [{"name": "여의도"}, {"name": "노량진"}, {"name": "동작"}, {"name": "고속터미널"}]},
         "path": {"points": [[126.924191, 37.521624], [127.004914, 37.504810]]}},
    ])
    raw_local = _kakao_route(1440, 0, [
        {"properties": {"type": "WALK", "time": 240, "distance": 250},
         "path": {"points": [[127.0040, 37.5790], [127.0042, 37.5792]]}},
        {"properties": {"type": "SUBWAY", "time": 1080, "distance": 5500,
                        "vehicles": [{"name": "수도권 9호선", "type": "일반"}],
                        "stops": [{"name": "여의도"}, {"name": "샛강"}, {"name": "노량진"}, {"name": "노들"}]},
         "path": {"points": [[126.924191, 37.521624], [126.953222, 37.512887]]}},
    ])
    normalized = [kakao_normalize_candidate(1, raw_express), kakao_normalize_candidate(2, raw_local)]
    assert normalized[0]["legs"][1]["vehicle_type"] == "급행"
    assert normalized[1]["legs"][1]["vehicle_type"] == "일반"

    enriched = enrich_candidates_for_selection(normalized, step45_dir=synthetic_line9_dir)
    assert enriched[0]["legs"][1]["train_type"] == "급행"
    assert enriched[0]["legs"][1]["onboard_direction"] == "상선"
    assert enriched[1]["legs"][1]["train_type"] == "일반"
    assert enriched[1]["legs"][1]["onboard_direction"] == "상선"
    assert enriched[0]["_step49_binding"]["provider_field_audit"]["waiting_time_verified"] is False
    assert enriched[0]["_step49_binding"]["provider_field_audit"]["walk_path_point_count"] == 2
    assert enriched[0]["_step49_binding"]["subway_legs"][0]["station_master"]["board"]["status"] == "matched"

    reverse = deepcopy(raw_express)
    reverse["steps"][1]["properties"]["stops"].reverse()
    reverse["steps"][1]["path"]["points"].reverse()
    reverse_candidate = enrich_candidates_for_selection(
        [kakao_normalize_candidate(3, reverse)], step45_dir=synthetic_line9_dir,
    )[0]
    assert reverse_candidate["legs"][1]["onboard_direction"] == "하선"
    assert reverse_candidate["legs"][1]["train_type"] == "급행"

    # Initial and selected API evidence must agree on staged_selection & expose de-identified diagnostics.
    initial = initial_experimental_evidence(normalized, departure_at=T_AM_WEEKDAY, step45_dir=str(synthetic_line9_dir))
    selected = selected_experimental_evidence(
        normalized, "c1", departure_at=T_AM_WEEKDAY, step45_dir=str(synthetic_line9_dir)
    )
    assert initial["experimental_candidate_id"] == "c2"
    assert initial["staged_selection"]["selected_candidate_id"] == "c2"
    assert initial["staged_selection"]["selected_candidate_id"] == selected["staged_selection"]["selected_candidate_id"]
    assert initial["staged_selection"]["recommendation_level"] == "mode_conditional_recommendation"
    assert initial["staged_selection"]["recommendation_contract"]["whole_route_recommendation"] is None
    assert initial["diagnostics"]["linkage"]["subway_link_rate"] == 1.0
    assert initial["diagnostics"]["linkage"]["line9_train_type_verified"] == 2
    assert "37.5425" not in str(initial["diagnostics"])
    assert "126.924191" not in str(initial["diagnostics"])


def test_legacy_first_boarding_id_cannot_override_staged_selection(monkeypatch):
    from api.services import route_multisource_experiment, route_step47_multisource_selection
    from api.services import route_step49_kakao_adapter, route_time_demand_experiment

    monkeypatch.setattr(route_multisource_experiment, "compare_historical_day_ranges", lambda *_a, **_k: {
        "candidate_id": "c2", "source": "historical", "compared_ids": ["c1", "c2"],
    })
    monkeypatch.setattr(route_time_demand_experiment, "compare_total_duration_bounds", lambda *_a, **_k: {
        "candidate_id": None, "reason": "time_unverified",
    })
    monkeypatch.setattr(route_step47_multisource_selection, "select_less_crowded_candidate", lambda *_a, **_k: {
        "selection_status": "selected", "selected_candidate_id": "c1", "selection_tier": "tier1_live_primary",
        "confidence": "high", "selection_basis": ["citydata_observed_segments"],
        "pareto_alternatives": [], "reason": None,
    })
    monkeypatch.setattr(route_step49_kakao_adapter, "build_request_diagnostics", lambda *_a, **_k: {})
    trial = initial_experimental_evidence([
        {"candidate_id": "c1", "duration_min": 20, "legs": []},
        {"candidate_id": "c2", "duration_min": 22, "legs": []},
    ])
    assert trial["experimental_candidate_id"] is None
    assert trial["scope"] == "withheld"
    assert trial["reason"] == "staged_historical_disagreement"
    assert trial["staged_selection"]["selected_candidate_id"] == "c1"


def test_real_kakao_bus_bis_identification_and_concordant_oa12913_guidance(synthetic_bus_data):
    road_dir, boardings = synthetic_bus_data
    # Kakao-format paths use the same geometry as the synthetic BIS catalog.
    raw_1711 = _kakao_route(1200, 0, [
        {"properties": {"type": "BUS", "time": 900, "distance": 1200,
                        "vehicles": [{"name": "1711", "type": "지선"}],
                        "stops": [{"name": "경복궁역3번출구"}, {"name": "통인시장종로구보건소"}, {"name": "효자동"}]},
         "path": {"points": [[126.972283, 37.577671], [126.971385, 37.580513], [126.970621, 37.583091]]}},
    ], route_type="BUS")
    # Omit middle stop ('코오롱아파트104동앞') to test geometry-verified unique gapped BIS fallback.
    raw_mapo05 = _kakao_route(1380, 0, [
        {"properties": {"type": "BUS", "time": 1080, "distance": 1100,
                        "vehicles": [{"name": "마포05", "type": "마을"}],
                        "stops": [{"name": "코오롱아파트106동앞"}, {"name": "코오롱아파트사거리"}]},
         "path": {"points": [[126.923101, 37.560909], [126.921975, 37.562293], [126.921394, 37.563035]]}},
    ], route_type="BUS")
    normalized = [kakao_normalize_candidate(1, raw_1711), kakao_normalize_candidate(2, raw_mapo05)]
    enriched = enrich_candidates_for_selection(
        normalized, road_source_dir=road_dir, step45_dir=road_dir
    )
    assert enriched[0]["legs"][0]["bis_route_id"] == "100100185"
    assert enriched[0]["legs"][0]["board_stop_id"] == "100000021"
    assert enriched[0]["legs"][0]["board_ars_id"] == "01116"
    assert enriched[1]["legs"][0]["bis_route_id"] == "113900011"
    assert enriched[1]["legs"][0]["board_stop_id"] == "113900017"
    assert enriched[1]["legs"][0]["board_ars_id"] == "14512"
    assert enriched[1]["_step49_binding"]["bus_legs"][0]["basis"] == "unique_bis_gapped_subsequence_and_provider_path"

    bus_flows = load_bus_flows(boardings)
    sel = select_less_crowded_candidate(enriched, departure_at=T_PM_WEEKDAY, now=T_PM_WEEKDAY, bus_flows=bus_flows, step45_dir=road_dir)
    assert sel["selection_status"] == "selected"
    assert sel["selected_candidate_id"] == "c2"
    assert sel["recommendation_level"] == "indirect_proxy_guidance"
    assert sel["recommendation_contract"]["mode_conditional_recommendation"] is None
    assert sel["recommendation_contract"]["indirect_proxy_guidance"]["candidate_id"] == "c2"
    assert sel["signals"]["bus_stop_historical_demand"]["not_vehicle_crowding"] is True

    diag = build_request_diagnostics(enriched, sel)
    assert diag["linkage"]["bus_bis_link_rate"] == 1.0
    assert diag["linkage"]["bus_ars_linked"] == 2

    # The other two synthetic rows disagree on absolute volume and peak ratio.
    bus_conflict = evaluate_bus_dual_track(
        [
            {"candidate_id": "a", "duration_min": 20, "legs": [{"mode": "bus", "line": "100", "board_stop_id": "S1", "board_ars_id": "A1"}]},
            {"candidate_id": "b", "duration_min": 22, "legs": [{"mode": "bus", "line": "200", "board_stop_id": "S2", "board_ars_id": "A2"}]},
        ],
        None, now=T_PM_WEEKDAY, bus_flows=bus_flows, hour=19,
    )
    assert bus_conflict["historical_stop_demand"]["candidate_id"] is None
    assert bus_conflict["historical_stop_demand"]["reason"] == "bus_demand_volume_vs_peak_ratio_conflict"


def test_kakao_walk_path_connects_to_sdot_and_guards_cross_sensor_claims(synthetic_sdot_data):
    from api.services.route_step46_open_data import load_sdot_locations

    data_dir, locations = synthetic_sdot_data
    locs = load_sdot_locations(str(locations))
    p_low = locs["4041"]
    p_high = locs["4048"]
    cands = [
        kakao_normalize_candidate(1, _kakao_route(1200, 0, [
            {"properties": {"type": "WALK", "time": 1200, "distance": 1200},
             "path": {"points": [[p_high["longitude"], p_high["latitude"]], [p_high["longitude"] + 0.0002, p_high["latitude"]]]}},
        ], route_type="WALK")),
        kakao_normalize_candidate(2, _kakao_route(1320, 0, [
            {"properties": {"type": "WALK", "time": 1320, "distance": 1300},
             "path": {"points": [[p_low["longitude"], p_low["latitude"]], [p_low["longitude"] + 0.0002, p_low["latitude"]]]}},
        ], route_type="WALK")),
    ]
    sdot = evaluate_sdot_walk_proxy(cands, departure_at=T_PM_WEEKDAY, step45_dir=data_dir)
    assert {cid: row["sensor_code"] for cid, row in sdot["details"].items()} == {"c1": "4048", "c2": "4041"}
    assert sdot["values"]["c1"] >= 2.0
    assert sdot["values"]["c2"] <= 1.25
    assert sdot["candidate_id"] == "c2"
    assert sdot["not_sensor_observation_radius"] is True
    assert sdot["not_absolute_walk_crowding"] is True
    assert sdot["sdot_comparison_mode"] == "cross_sensor_relative_surge_guidance"

    # Two sensors both near normal baseline at 08:00 -> must NOT claim cross-sensor winner!
    mild = evaluate_sdot_walk_proxy(cands, departure_at=T_AM_WEEKDAY, step45_dir=data_dir)
    assert set(mild["values"]) == {"c1", "c2"}
    assert mild["values"]["c1"] != mild["values"]["c2"]
    assert max(mild["values"].values()) < 2.0
    assert mild["candidate_id"] is None
    assert mild["reason"] == "cross_sensor_surge_separation_insufficient"


def test_fairness_subset_coverage_cross_tier_conflict_and_p1_subway_safeguards(synthetic_line9_dir):
    cands = [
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
        {"candidate_id": "c_bus_only", "duration_min": 23, "transfers": 0, "modes": ["walk", "bus"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "bus", "duration_min": 17, "line": "9999"},
            {"mode": "walk", "duration_min": 2}]},
    ]
    # 1) Subset coverage: only 2 of 3 eligible candidates compared on subway -> never whole_route!
    sel = select_less_crowded_candidate(cands, departure_at=T_AM_WEEKDAY, timing_verified=True, step45_dir=synthetic_line9_dir)
    assert sel["selected_candidate_id"] == "c_loc"
    assert sel["recommendation_level"] == "mode_conditional_recommendation"
    assert sel["comparison_coverage"] == "subset_of_eligible_cohort"
    assert sel["compared_ids"] == ["c_exp", "c_loc"]
    assert sel["uncompared_eligible_ids"] == ["c_bus_only"]
    assert sel["signals"]["subway_multi_leg_exposure"]["comparison_method"] == "strict_time_split_invariant_bound_dominance"

    # Live P/S favors c_exp while synthetic onboard evidence favors c_loc.
    conflict = select_less_crowded_candidate(
        cands[:2], departure_at=T_AM_WEEKDAY, timing_verified=True, step45_dir=synthetic_line9_dir,
        citydata_decision={"scope": "observed_segments", "candidate_id": "c_exp", "eligible_ids": ["c_exp", "c_loc"]},
    )
    assert conflict["selection_status"] == "tradeoff_alternatives"
    assert conflict["selected_candidate_id"] is None
    assert conflict["reason"] == "cross_tier_major_transit_burden_conflict"
    assert {a["candidate_id"] for a in conflict["pareto_alternatives"]} == {"c_exp", "c_loc"}
    assert conflict["comparison_scopes"]["citydata_observed_segments"] == ["c_exp", "c_loc"]
    assert conflict["comparison_scopes"]["subway_multi_leg_exposure"] == ["c_exp", "c_loc"]

    # 3) Cross-operator holiday mismatch guard (Saturday Q3 vs merged 휴일 Line 9 -> fail closed!).
    cross_cands = [
        cands[0],
        {"candidate_id": "c_l5", "duration_min": 23, "transfers": 0, "modes": ["walk", "subway"], "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 17, "line": "5호선",
             "stops": [{"name": "여의도"}, {"name": "여의나루"}, {"name": "마포"}]},
            {"mode": "walk", "duration_min": 2}]},
    ]
    sat_cross = compare_subway_exposure(cross_cands, departure_at=T_AM_SATURDAY, timing_verified=True, step45_dir=synthetic_line9_dir)
    assert sat_cross["candidate_id"] is None
    assert sat_cross["reason"] == "cross_operator_holiday_definition_mismatch"
    assert sat_cross["is_official_threshold"] is False

    wk_cross = compare_subway_exposure(cross_cands, departure_at=T_AM_WEEKDAY, timing_verified=True, step45_dir=synthetic_line9_dir)
    assert wk_cross["candidate_id"] == "c_l5"
    assert wk_cross["is_official_threshold"] is False

    # 4) Chatbot narrates subset scope and indirect_proxy_guidance clearly.
    msg = RouteAgent._interpret({"ok": True, "data": {
        "route_request_id": "RR49", "route_status": "ready", "completed_valid_route": True, "provider": "kakao",
        "route_candidates": [{"candidate_id": "c_exp"}, {"candidate_id": "c_loc"}, {"candidate_id": "c_bus_only"}],
        "multisource_initial_experiment": {
            "experimental_candidate_id": None, "scope": "withheld",
            "staged_selection": {
                "selection_status": "selected",
                "recommendation_level": "mode_conditional_recommendation",
                "selected_candidate_id": "c_loc",
                "selection_tier": "tier2_historical_onboard",
                "selection_basis": ["subway_multi_leg_exposure"],
                "feasible_cohort": ["c_exp", "c_loc", "c_bus_only"],
                "compared_ids": ["c_exp", "c_loc"],
            },
        },
    }}, "request_return_route")
    assert "수단별 조건부 비교" in msg.answer
    assert "적격 3개 중 2개 비교" in msg.answer
    assert "2번 경로" in msg.answer
