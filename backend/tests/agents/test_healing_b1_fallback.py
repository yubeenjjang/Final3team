"""B1 gets one bounded chance after model failure, never on stale policy."""

from copy import deepcopy

import pytest

from agents.healing_fallback import prepare_recovery_with_b1_fallback


INCIDENT = {"incident_id": "inc-1", "metric_id": "rqm-1",
            "sample_count": 30, "duplicate_ratio": 0.1,
            "internal_p95_ms": 4100, "upstream_p95_ms": 300}
POLICY = {"incident_id": "inc-1", "policy_version": "v1",
          "allowed": [{"action": "bounded_queue_adjust"}],
          "not_allowed": [], "active_actions": [],
          "limits": {"max_attempts_per_incident": 3,
                     "attempts_used": 0, "max_active_actions": 1}}


def fail(_):
    raise TimeoutError("model unavailable")


def diagnose(context):
    return {"cause": "capacity", "reason": "queue growth",
            "evidence_refs": [context["metric_id"]]}


def recover(context):
    return {"decision": "select", "action": "bounded_queue_adjust",
            "reason": "bounded queue", "evidence_refs": context["evidence_refs"]}


def run(*, incident=None, initial=None, current=None, model_diagnosis=fail,
        model_recovery=fail, b1_diagnosis=diagnose, b1_recovery=recover,
        allowed=True, remaining=30):
    return prepare_recovery_with_b1_fallback(
        INCIDENT if incident is None else incident,
        POLICY if initial is None else initial,
        POLICY if current is None else current,
        model_diagnosis, model_recovery, b1_diagnosis, b1_recovery,
        w48_allows_b1=allowed, seconds_remaining=remaining,
    )


def test_diagnosis_timeout_hands_off_once_and_marks_rule_source():
    calls = []

    def rule_diagnosis(context):
        calls.append("diagnosis")
        return diagnose(context)

    def rule_recovery(context):
        calls.append("recovery")
        return recover(context)

    result = run(b1_diagnosis=rule_diagnosis, b1_recovery=rule_recovery)
    assert calls == ["diagnosis", "recovery"]
    assert result["decision"] == "candidate"
    assert result["decision_source"] == "rule"
    assert result["fallback_reason"] == "judge_unavailable"
    assert result["a19_body"]["evidence_refs"] == ["rqm-1"]
    assert result["a19_body"]["action"] == "bounded_queue_adjust"


def test_recovery_model_failure_can_use_rule_under_same_policy():
    result = run(model_diagnosis=diagnose, model_recovery=fail)
    assert result["decision"] == "candidate"
    assert result["decision_source"] == "rule"


def test_forbidden_model_action_never_becomes_body_but_rule_may_recover():
    result = run(model_diagnosis=diagnose, model_recovery=lambda context: {
        "decision": "select", "action": "rollback", "reason": "unsafe model action",
        "evidence_refs": context["evidence_refs"],
    })
    assert result["decision"] == "candidate"
    assert result["decision_source"] == "rule"
    assert result["fallback_reason"] == "invalid_or_forbidden_action"
    assert result["a19_body"]["action"] == "bounded_queue_adjust"


@pytest.mark.parametrize("allowed,remaining", [
    (False, 30), (True, 0), (True, -1), (True, 301), (True, True),
])
def test_no_policy_permission_or_time_prevents_rule_call(allowed, remaining):
    result = run(allowed=allowed, remaining=remaining,
                 b1_diagnosis=lambda _: pytest.fail("B1 must not run"))
    assert result["decision"] == "defer"
    assert result["decision_source"] == "none"
    assert result["a19_body"] is None


def test_stale_or_exhausted_a18_prevents_rule_call():
    changed = deepcopy(POLICY)
    changed["not_allowed"] = [{"action": "bounded_queue_adjust", "reason": "disabled"}]
    changed["allowed"] = []
    exhausted = deepcopy(POLICY)
    exhausted["limits"]["attempts_used"] = 3
    version_changed = {**POLICY, "policy_version": "v2"}
    for current in (changed, exhausted, version_changed):
        result = run(current=current,
                     b1_diagnosis=lambda _: pytest.fail("B1 must not run"))
        assert result["decision_source"] == "none"
        assert result["a19_body"] is None


def test_insufficient_sample_never_uses_b1():
    result = run(incident={**INCIDENT, "sample_count": 29},
                 b1_diagnosis=lambda _: pytest.fail("B1 must not run"))
    assert result["reason"] == "insufficient_sample"
    assert result["decision_source"] == "none"


def test_b1_forbidden_action_still_produces_no_body():
    result = run(b1_recovery=lambda context: {
        "decision": "select", "action": "rollback", "reason": "unsafe",
        "evidence_refs": context["evidence_refs"],
    })
    assert result["decision"] == "defer"
    assert result["decision_source"] == "none"
    assert result["a19_body"] is None


def test_successful_model_does_not_call_b1():
    result = run(model_diagnosis=diagnose, model_recovery=recover,
                 b1_diagnosis=lambda _: pytest.fail("B1 must not run"))
    assert result["decision"] == "candidate"
    assert result["decision_source"] == "agent"
    assert result["fallback_reason"] is None


@pytest.mark.parametrize("bad_reply", [None, {}, {"cause": "capacity", "evidence_refs": ["other"]}])
def test_malformed_diagnosis_can_only_recover_through_validated_rules(bad_reply):
    result = run(model_diagnosis=lambda _: bad_reply)
    assert result["decision_source"] == "rule"
    assert result["fallback_reason"] == "invalid_judgment"
    assert result["a19_body"]["evidence_refs"] == ["rqm-1"]


def test_rule_timeout_stops_without_another_rule_attempt():
    calls = []

    def broken_rule(_):
        calls.append("rule")
        raise TimeoutError("rule unavailable")

    result = run(b1_diagnosis=broken_rule)
    assert calls == ["rule"]
    assert result["decision_source"] == "none"
    assert result["a19_body"] is None


def test_explicit_model_abstention_does_not_trigger_rule_override():
    result = run(model_diagnosis=diagnose, model_recovery=lambda _: {
        "decision": "defer", "action": None, "reason": "uncertain evidence",
        "evidence_refs": ["rqm-1"],
    }, b1_diagnosis=lambda _: pytest.fail("abstention must not trigger B1"))
    assert result["decision"] == "defer"
    assert result["decision_source"] == "none"
    assert result["a19_body"] is None
