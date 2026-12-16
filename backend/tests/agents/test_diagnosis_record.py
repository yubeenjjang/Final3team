from copy import deepcopy
import json

import pytest

from agents.diagnosis_record import prepare_diagnosis_record
from agents.healing_input import normalize_diagnosis_snapshot
from agents.roles.diagnosis import diagnose_route_overload
from test_healing_input import snapshot


def example(cause="capacity"):
    diagnosis = diagnose_route_overload(normalize_diagnosis_snapshot(snapshot()),
        lambda c: {"cause": cause, "reason": "private model prose", "evidence_refs": [c["metric_id"]]})
    receipt = {"incident_id": diagnosis["incident_id"], "agent_name": "diagnosis",
               "agent_run_id": "ar_diag123", "status": "ok"}
    return diagnosis, receipt


def test_cause_is_hypothesis_not_verified_fact_and_model_prose_is_excluded():
    diagnosis, receipt = example()
    diagnosis["facts"]["destination"] = "private location"
    diagnosis["raw_response"] = "private response"
    body = prepare_diagnosis_record(diagnosis, receipt)
    assert body["hypotheses"] == [{"cause": "capacity", "evidence_refs": ["rqm_3"]}]
    assert "cause" not in body["verified_facts"]
    assert body["agent_run_id"] == "ar_diag123" and body["evidence_refs"] == ["rqm_3"]
    assert "private" not in json.dumps(body)
    assert body["verified_facts"]["impact"]["status"] == "unconfirmed"


def test_uncertain_diagnosis_remains_unknown_not_a_claimed_cause():
    body = prepare_diagnosis_record(*example("uncertain"))
    assert not body["hypotheses"]
    assert "cause_uncertain" in body["unknowns"]
    assert "configured_concurrency_limit_unavailable" in body["unknowns"]


@pytest.mark.parametrize("patch", [
    {"incident_id": "inc_other"}, {"agent_name": "recovery"},
    {"status": "failed"}, {"agent_run_id": "ar_bad"},
])
def test_only_saved_normal_diagnosis_for_same_incident_is_accepted(patch):
    diagnosis, receipt = example()
    with pytest.raises(ValueError):
        prepare_diagnosis_record(diagnosis, {**receipt, **patch})


@pytest.mark.parametrize("key,value", [
    ("sample_count", True), ("sample_count", 29),
    ("internal_p95_ms", float("nan")), ("upstream_p95_ms", float("inf")),
    ("queue_depth", "private location"), ("duplicate_ratio_lower_bound", 1.1),
    ("upstream_status", "private text"),
])
def test_invalid_observations_cannot_be_stored_as_facts(key, value):
    diagnosis, receipt = example()
    diagnosis["facts"][key] = value
    with pytest.raises(ValueError):
        prepare_diagnosis_record(diagnosis, receipt)


def test_nested_baseline_is_narrow_and_cannot_claim_healthy():
    diagnosis, receipt = example()
    diagnosis["facts"]["baseline_30s"] = {
        "from": "2026-12-14T00:00:00+00:00", "to": "2026-12-14T00:00:30+00:00",
        "complete": True, "metric_ids": ["rqm_4", "rqm_5", "rqm_6"],
        "p95_ms": 3500, "health_status": "healthy", "secret": "private address"}
    before = deepcopy(diagnosis)
    body = prepare_diagnosis_record(diagnosis, receipt)
    baseline = body["verified_facts"]["observations"]["baseline_30s"]
    assert baseline["health_status"] == "unverified_pre_detection_window"
    assert baseline["p95_aggregation"] == "max_of_10s_windows_not_raw_30s"
    assert "private" not in json.dumps(body)
    assert diagnosis == before
    body["evidence_refs"].append("rqm_7")
    assert diagnosis["evidence_refs"] == ["rqm_3"]


@pytest.mark.parametrize("refs", [["rqm_3", "rqm_3"], ["raw secret"], [{}], []])
def test_malformed_evidence_is_rejected(refs):
    diagnosis, receipt = example()
    diagnosis["evidence_refs"] = refs
    with pytest.raises(ValueError):
        prepare_diagnosis_record(diagnosis, receipt)
