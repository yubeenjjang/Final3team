"""Trusted observation boundaries before any recovery model call."""

from copy import deepcopy

import pytest

from agents.healing_flow import prepare_route_recovery_from_snapshot
from agents.healing_input import normalize_diagnosis_snapshot


def snapshot():
    return {
        "incident_id": "inc_case", "metric_id": "rqm_3", "evidence_refs": ["rqm_3"],
        "window_at": "2026-12-11T01:00:20+00:00", "phase": "fault",
        "sample_count": 36, "p95_ms": 4500, "upstream_status": "normal",
        "offered_requests": 40, "valid_completed_count": 10,
        "rejections": 20, "timeouts": 10, "duplicate_ratio": 0.9,
        "detection": {
            "from": "2026-12-11T01:00:00+00:00", "to": "2026-12-11T01:00:30+00:00",
            "evidence_refs": ["rqm_1", "rqm_2", "rqm_3"], "sample_count": 36,
            "p95_ms": 4500, "sample_status": "valid", "upstream_status": "normal",
        },
    }


def test_last_slice_cannot_supply_full_window_impact_or_r1_ratio():
    value = normalize_diagnosis_snapshot(snapshot())
    assert value["metric_id"] == "rqm_3"
    assert "offered_requests" not in value
    assert "duplicate_ratio" not in value


@pytest.mark.parametrize("field,value", [
    ("metric_id", "rqm_2"),
    ("window_at", "2026-12-11T01:00:10+00:00"),
    ("evidence_refs", ["rqm_2"]),
    ("sample_count", 35),
])
def test_mismatched_observation_never_calls_models(field, value):
    data = deepcopy(snapshot())
    data[field] = value

    def forbidden(*_):
        pytest.fail("invalid observation reached a model")

    result = prepare_route_recovery_from_snapshot(data, {}, {}, forbidden, forbidden)
    assert result["reason"] == "invalid_observation"
    assert result["a19_body"] is None


def impact():
    return {"complete": True, "metric_ids": ["rqm_1", "rqm_2", "rqm_3"],
            "offered_requests": 100, "accepted_count": 90, "valid_completed_count": 70,
            "rejections": 10, "timeouts": 15, "errors": 5,
            "valid_completed_rate": 0.7, "error_rate": 0.3,
            "duplicate_ratio_lower_bound": 0.6}


def test_complete_impact_replaces_single_slice_counts_and_retains_bound():
    data = {**snapshot(), "impact_30s": impact()}
    result = normalize_diagnosis_snapshot(data)
    assert result["offered_requests"] == 100
    assert result["duplicate_ratio_lower_bound"] == 0.6
    assert result["duplicate_ratio"] == 0.6


def test_low_bound_does_not_claim_low_actual_duplication():
    data = {**snapshot(), "impact_30s": {**impact(), "duplicate_ratio_lower_bound": 0.4}}
    result = normalize_diagnosis_snapshot(data)
    assert "duplicate_ratio" not in result
    assert result["duplicate_ratio_lower_bound"] == 0.4


def test_incomplete_impact_does_not_supply_full_window_counts():
    result = normalize_diagnosis_snapshot({**snapshot(), "impact_30s": {"complete": False}})
    assert "offered_requests" not in result


@pytest.mark.parametrize("change", [{"metric_ids": ["other"]},
    {"valid_completed_rate": 0.9}, {"offered_requests": -1},
    {"duplicate_ratio_lower_bound": float("nan")}])
def test_invalid_complete_impact_is_rejected(change):
    with pytest.raises(ValueError):
        normalize_diagnosis_snapshot({**snapshot(), "impact_30s": {**impact(), **change}})


def test_diagnosis_receives_raw_detection_p95_and_explicit_window_scopes():
    from agents.roles.diagnosis import diagnose_route_overload
    observed = []
    normalized = normalize_diagnosis_snapshot({**snapshot(), "impact_30s": impact()})

    def judge(context):
        observed.append(context)
        return {"cause": "uncertain", "evidence_refs": [context["metric_id"]]}

    diagnose_route_overload(normalized, judge)
    facts = observed[0]["facts"]
    assert facts["detection_p95_ms_30s"] == 4500
    assert facts["offered_requests"] == 100
    assert facts["observation_scope"]["representative_window_seconds"] == 10
    assert facts["observation_scope"]["impact_window_seconds"] == 30
    assert facts["observation_scope"]["duplicate_ratio_meaning"] == "lower_bound_not_exact"
    assert facts["observation_scope"]["internal_latency_measurement"] == "w49_observed_db_work_only"
    assert facts["observation_scope"]["queue_depth_measurement"] == "unavailable"


def test_baseline_is_adjacent_and_retains_unknown_capacity():
    data = snapshot()
    data["baseline_30s"] = {**impact(), "from": "2026-12-11T00:59:30+00:00",
        "to": "2026-12-11T01:00:00+00:00", "metric_ids": ["rqm_b1", "rqm_b2", "rqm_b3"],
        "p95_ms": 100, "internal_p95_ms": 20, "upstream_p95_ms": 80}
    result = normalize_diagnosis_snapshot(data)
    assert result["baseline_30s"]["p95_ms"] == 100
    assert result["baseline_30s"]["health_status"] == "unverified_pre_detection_window"
    assert result["baseline_30s"]["p95_aggregation"] == "max_of_10s_windows_not_raw_30s"
    assert result["configured_concurrency_limit"] is None
    data["baseline_30s"]["to"] = "2026-12-11T01:00:10+00:00"
    with pytest.raises(ValueError):
        normalize_diagnosis_snapshot(data)
