"""Service wiring sequence before actual authenticated deployment."""

from agents.healing_service_adapter import prepare_a2_from_service
from agents.healing_service_adapter import prepare_a2_with_internal_service
from test_healing_input import snapshot
from unittest.mock import Mock


def test_a2_reloads_policy_after_judgment_and_preserves_evidence():
    calls = []
    data = snapshot()
    policy = {"incident_id": "inc_case", "policy_version": "v1",
              "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
              "active_actions": [], "limits": {"max_active_actions": 1,
              "max_attempts_per_incident": 3, "attempts_used": 0}}

    def observation(iid):
        calls.append("observation")
        assert iid == "inc_case"
        return data

    def load_policy(iid):
        calls.append("policy")
        return policy

    def diagnosis(context):
        calls.append("diagnosis")
        return {"cause": "capacity", "evidence_refs": [context["metric_id"]]}

    def recovery(context):
        calls.append("recovery")
        return {"decision": "select", "action": "bounded_queue_adjust",
                "reason": "capacity", "evidence_refs": context["evidence_refs"]}

    result = prepare_a2_from_service("inc_case", load_observation=observation,
        load_policy=load_policy, diagnosis_judge=diagnosis, recovery_judge=recovery)
    assert calls == ["observation", "policy", "diagnosis", "recovery", "policy"]
    assert result["a19_body"]["evidence_refs"] == ["rqm_3"]
    assert result["diagnosis"]["impact"]["status"] == "unconfirmed"


def test_policy_revoked_during_model_call_prevents_body():
    initial = {"incident_id": "inc_case", "policy_version": "v1",
               "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
               "active_actions": [], "limits": {"max_active_actions": 1,
               "max_attempts_per_incident": 3, "attempts_used": 0}}
    revoked = {**initial, "allowed": [], "not_allowed": [
        {"action": "bounded_queue_adjust", "reason": "policy changed"}]}
    load_policy = Mock(side_effect=[initial, revoked])
    result = prepare_a2_from_service(
        "inc_case", load_observation=lambda _: snapshot(), load_policy=load_policy,
        diagnosis_judge=lambda ctx: {"cause": "capacity", "evidence_refs": [ctx["metric_id"]]},
        recovery_judge=lambda ctx: {"decision": "select", "action": "bounded_queue_adjust",
                                   "reason": "capacity", "evidence_refs": ctx["evidence_refs"]},
    )
    assert load_policy.call_count == 2
    assert result["reason"] == "a18_recheck_rejected"
    assert result["a19_body"] is None


def test_observation_read_failure_never_calls_policy_or_models():
    observation = Mock(side_effect=TimeoutError("service unavailable"))
    policy, diagnosis, recovery = Mock(), Mock(), Mock()
    result = prepare_a2_from_service("inc_case", load_observation=observation,
        load_policy=policy, diagnosis_judge=diagnosis, recovery_judge=recovery)
    assert result["reason"] == "service_unavailable"
    assert result["a19_body"] is None
    for dependency in (policy, diagnosis, recovery):
        dependency.assert_not_called()


def test_internal_service_models_are_converted_without_submitting_plan():
    from types import SimpleNamespace

    policy = {"incident_id": "inc_case", "policy_version": "v1",
              "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
              "active_actions": [], "limits": {"max_active_actions": 1,
              "max_attempts_per_incident": 3, "attempts_used": 0}}
    response = Mock()
    response.model_dump.return_value = policy
    backend = Mock()
    backend.allowed_actions.return_value = response
    service = SimpleNamespace(build_diagnosis_input=Mock(return_value=snapshot()),
                              healing_service=backend)
    result = prepare_a2_with_internal_service(
        "inc_case", service=service,
        diagnosis_judge=lambda ctx: {"cause": "capacity", "evidence_refs": [ctx["metric_id"]]},
        recovery_judge=lambda ctx: {"decision": "select", "action": "bounded_queue_adjust",
                                   "reason": "capacity", "evidence_refs": ctx["evidence_refs"]},
    )
    service.build_diagnosis_input.assert_called_once_with("inc_case")
    assert backend.allowed_actions.call_count == 2
    response.model_dump.assert_called_with(mode="json")
    assert result["decision"] == "candidate"
    backend.submit_plan.assert_not_called()


def test_policy_refresh_outage_is_not_reported_as_model_failure():
    policy = {"incident_id": "inc_case", "policy_version": "v1",
              "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
              "active_actions": [], "limits": {"max_active_actions": 1,
              "max_attempts_per_incident": 3, "attempts_used": 0}}
    result = prepare_a2_from_service(
        "inc_case", load_observation=lambda _: snapshot(),
        load_policy=Mock(side_effect=[policy, TimeoutError("policy unavailable")]),
        diagnosis_judge=lambda ctx: {"cause": "capacity", "evidence_refs": [ctx["metric_id"]]},
        recovery_judge=lambda ctx: {"decision": "select", "action": "bounded_queue_adjust",
                                   "reason": "capacity", "evidence_refs": ctx["evidence_refs"]},
    )
    assert result["reason"] == "policy_refresh_unavailable"
    assert result["decision"] == "defer"
    assert result["a19_body"] is None
