"""Service wiring sequence before actual authenticated deployment."""

from agents.healing_service_adapter import prepare_a2_from_service
from test_healing_input import snapshot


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
