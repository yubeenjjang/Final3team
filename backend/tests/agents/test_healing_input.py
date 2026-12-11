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
