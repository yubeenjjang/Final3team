"""The experimental selector never upgrades references into whole-route crowd."""

from api.services.route_multisource_experiment import compare_candidates


CANDIDATES = [
    {"candidate_id": "a", "duration_min": 30, "transfers": 1},
    {"candidate_id": "b", "duration_min": 34, "transfers": 0},
    {"candidate_id": "c", "duration_min": 38, "transfers": 1},
]


def subway(value, basis="weekday_08_2026q3", coverage=1):
    return {"kind": "historical", "unit": "percent_capacity", "scope": "boarding_station",
            "basis": basis, "verified": True, "coverage": coverage, "value": value}


def bus(value):
    return {"kind": "live", "unit": "ordinal_crowding_code", "scope": "identified_vehicle",
            "basis": "same_120s_window", "verified": True, "coverage": 1, "value": value}


def test_independent_sources_make_different_conditional_proposals():
    rows = {"a": {"subway_boarding": subway(76.6), "bus_vehicle": bus(5)},
            "b": {"subway_boarding": subway(61.8), "bus_vehicle": bus(4),
                  "utic_incident": {"status": "nearby"}},
            "c": {"subway_boarding": subway(89.0), "bus_vehicle": bus(3),
                  "topis_road": {"status": "mapped"}, "sdot_flow": {"status": "nearby"}}}
    result = compare_candidates(CANDIDATES, rows, citydata_decision={
        "scope": "observed_segments", "candidate_id": "a", "message": "P 관측 구간 우위"})
    assert result["cohort"] == ["a", "b", "c"]
    assert result["proposals"]["citydata_observed_segments"]["candidate_id"] == "a"
    assert result["proposals"]["subway_boarding"]["candidate_id"] == "b"
    assert result["proposals"]["bus_vehicle"]["candidate_id"] == "c"
    assert result["whole_route_candidate_id"] is None
    assert result["costs"]["b"] == {"extra_minutes": 4, "transfers": 0}
    assert result["references"]["b"]["utic_incident"] == "reference_only"

    without_bus = compare_candidates(CANDIDATES, {k: {n: v for n, v in r.items()
        if n != "bus_vehicle"} for k, r in rows.items()})
    assert without_bus["proposals"]["bus_vehicle"]["candidate_id"] is None
    assert without_bus["proposals"]["subway_boarding"]["candidate_id"] == "b"
    without_subway = compare_candidates(CANDIDATES, {k: {n: v for n, v in r.items()
        if n != "subway_boarding"} for k, r in rows.items()})
    assert without_subway["proposals"]["subway_boarding"]["candidate_id"] is None
    assert without_subway["proposals"]["bus_vehicle"]["candidate_id"] == "c"
    assert "citydata_observed_segments" not in compare_candidates(CANDIDATES, rows)["proposals"]
    without_references = compare_candidates(CANDIDATES, {k: {n: v for n, v in r.items()
        if n not in ("utic_incident", "topis_road", "sdot_flow")} for k, r in rows.items()})
    assert without_references["proposals"]["subway_boarding"]["candidate_id"] == "b"
    assert without_references["proposals"]["bus_vehicle"]["candidate_id"] == "c"


def test_time_basis_coverage_and_identity_fail_closed():
    rows = {"a": {"subway_boarding": subway(76.6)},
            "b": {"subway_boarding": subway(61.8, basis="weekday_0830_2026q3")}}
    assert compare_candidates(CANDIDATES[:2], rows)["proposals"]["subway_boarding"]["reason"] == "different_time_or_source_basis"
    rows["b"]["subway_boarding"] = subway(61.8, coverage=.7)
    assert compare_candidates(CANDIDATES[:2], rows)["proposals"]["subway_boarding"]["reason"] == "coverage_gap"
    rows["b"]["subway_boarding"]["verified"] = False
    result = compare_candidates(CANDIDATES[:2], rows)["proposals"]["subway_boarding"]
    assert result["candidate_id"] is None and result["excluded"]["b"] == "identity_or_time_unverified"


def test_missing_bus_code_and_reference_cannot_create_a_proposal():
    rows = {"a": {"bus_vehicle": bus(0), "sdot_flow": {"count": 100}},
            "b": {"bus_vehicle": bus(4), "topis_road": {"speed": 22}}}
    result = compare_candidates(CANDIDATES[:2], rows)
    assert result["proposals"]["bus_vehicle"]["candidate_id"] is None
    assert result["proposals"]["bus_vehicle"]["excluded"]["a"] == "missing_value"
    assert result["whole_route_candidate_id"] is None
