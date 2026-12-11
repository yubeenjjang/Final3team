"""Diagnosis reports observed impact without guessing a severity level."""

import pytest

from agents.roles.diagnosis import diagnose_route_overload, summarize_route_impact


def test_counts_expose_valid_completion_and_unserved_load_separately():
    impact = summarize_route_impact({
        "offered_requests": 24, "valid_completed_count": 4,
        "rejections": 3, "timeouts": 5,
    })
    assert impact == {"status": "measured", "severity": "unclassified",
                      "offered_requests": 24, "valid_completed_count": 4,
                      "not_valid_completed_count": 20,
                      "valid_completed_rate": 4 / 24,
                      "rejections": 3, "timeouts": 5}


@pytest.mark.parametrize("counts", [
    {}, {"offered_requests": 24},
    {"offered_requests": 0, "valid_completed_count": 0, "rejections": 0, "timeouts": 0},
])
def test_missing_or_empty_observation_remains_unconfirmed(counts):
    assert summarize_route_impact(counts) == {
        "status": "unconfirmed", "severity": "unclassified"}


@pytest.mark.parametrize("counts", [
    {"offered_requests": -1}, {"offered_requests": True},
    {"offered_requests": 10, "valid_completed_count": 11, "rejections": 0, "timeouts": 0},
    {"offered_requests": 10, "valid_completed_count": 2, "rejections": 11, "timeouts": 0},
])
def test_invalid_counts_are_rejected(counts):
    with pytest.raises(ValueError):
        summarize_route_impact(counts)


def test_diagnosis_keeps_impact_outside_model_cause_claim():
    incident = {"incident_id": "inc-1", "metric_id": "metric-1", "sample_count": 30,
                "duplicate_ratio": 0.1, "offered_requests": 24,
                "valid_completed_count": 4, "rejections": 3, "timeouts": 5}
    result = diagnose_route_overload(incident, lambda context: {
        "cause": "capacity", "reason": "queue growth",
        "evidence_refs": [context["metric_id"]],
    })
    assert result["decision"] == "diagnosed"
    assert result["impact"]["not_valid_completed_count"] == 20
    assert result["impact"]["severity"] == "unclassified"
