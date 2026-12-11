"""A-1/A-2 model cause claims require matching observed duplication."""

import pytest

from agents.roles.diagnosis import diagnose_route_overload


def _incident(**changes):
    return {"incident_id": "inc-1", "metric_id": "metric-1",
            "sample_count": 30, **changes}


def _duplicate_judge(context):
    return {"cause": "duplicate_work", "reason": "repeated requests",
            "evidence_refs": [context["metric_id"]]}


def test_a1_duplicate_cause_requires_observed_ratio_at_existing_threshold():
    result = diagnose_route_overload(_incident(duplicate_ratio=0.5), _duplicate_judge)
    assert result["decision"] == "diagnosed"
    assert result["cause"] == "duplicate_work"
    assert result["facts"]["duplicate_ratio"] == 0.5


@pytest.mark.parametrize("ratio", [None, 0.0, 0.49])
def test_a2_or_missing_ratio_cannot_be_labeled_duplicate_work(ratio):
    incident = _incident() if ratio is None else _incident(duplicate_ratio=ratio)
    result = diagnose_route_overload(incident, _duplicate_judge)
    assert result["decision"] == "defer"
    assert result["reason"] == "unsupported_cause"


@pytest.mark.parametrize("ratio", [-0.1, 1.1, float("nan"), float("inf"), True, "0.8"])
def test_invalid_ratio_never_reaches_model(ratio):
    def fail(_):
        raise AssertionError("model must not run")

    result = diagnose_route_overload(_incident(duplicate_ratio=ratio), fail)
    assert result["decision"] == "defer"
    assert result["reason"] == "invalid_metric"
