"""Offline A18/Recovery-to-A19 boundary tests; no API or action is called."""

import unittest

from agents.a19_plan import build_a19_select_payload
from agents.healing_contract import normalize_a18_policy, propose_from_a18
from agents.roles.diagnosis import diagnose_route_overload


class A19PlanTests(unittest.TestCase):
    def setUp(self):
        self.diagnosis = {
            "incident_id": "inc_123456", "decision": "diagnosed",
            "cause": "capacity", "evidence_refs": ["metric_123456"],
        }
        self.a18 = {
            "incident_id": "inc_123456", "policy_version": "w48-v1",
            "allowed": [{"action": "bounded_queue_adjust"}],
            "not_allowed": [{"action": "singleflight_enable",
                             "reason": "independent toggle missing"}],
            "active_actions": [],
            "limits": {"max_attempts_per_incident": 3,
                       "attempts_used": 1, "max_active_actions": 1},
        }
        self.proposal = {
            "incident_id": "inc_123456", "decision": "select",
            "action": "bounded_queue_adjust", "reason": "queue is saturated",
            "stop_condition": "ignore this model-supplied text",
            "policy_version": "w48-v1", "evidence_refs": ["metric_123456"],
        }

    def build(self):
        return build_a19_select_payload(self.diagnosis, self.a18, self.proposal)

    def test_selected_action_becomes_a19_body_without_model_stop_condition(self):
        body = self.build()
        self.assertEqual({
            "decision": "select", "action": "bounded_queue_adjust",
            "reasons": ["queue is saturated"], "rejected_actions": [],
            "evidence_refs": ["metric_123456"],
        }, body)
        self.assertNotIn("stop_condition", body)
        self.assertNotIn("policy_version", body)

    def test_denied_action_and_conflicting_policy_are_rejected(self):
        self.proposal["action"] = "singleflight_enable"
        with self.assertRaises(ValueError):
            self.build()
        self.a18["allowed"].append({"action": "singleflight_enable"})
        with self.assertRaises(ValueError):
            normalize_a18_policy(self.a18, incident_id="inc_123456")

    def test_stale_or_tampered_handoff_is_rejected(self):
        original = self.proposal.copy()
        for change in (
            {"policy_version": "old"},
            {"incident_id": "inc_other"},
            {"evidence_refs": ["metric_other"]},
            {"decision": "defer", "action": None},
        ):
            with self.subTest(change=change):
                self.proposal = {**original, **change}
                with self.assertRaises(ValueError):
                    self.build()

    def test_uncertain_cause_and_exhausted_budget_are_rejected(self):
        self.diagnosis["cause"] = "uncertain"
        with self.assertRaises(ValueError):
            self.build()
        self.diagnosis["cause"] = "invented_cause"
        with self.assertRaises(ValueError):
            self.build()
        self.diagnosis["cause"] = "capacity"
        self.a18["limits"]["attempts_used"] = 3
        with self.assertRaises(ValueError):
            self.build()

    def test_rejected_actions_have_structured_reasons(self):
        self.proposal["rejected_actions"] = [
            {"action": "singleflight_enable", "reason": "no independent toggle"}]
        self.assertEqual(self.proposal["rejected_actions"], self.build()["rejected_actions"])
        self.proposal["rejected_actions"] = ["singleflight_enable"]
        with self.assertRaises(ValueError):
            self.build()

    def test_denied_policy_reason_is_kept_in_a19_body(self):
        self.proposal["rejected_actions"] = list(self.a18["not_allowed"])
        body = self.build()
        self.assertEqual(self.a18["not_allowed"], body["rejected_actions"])

    def test_diagnosis_to_a18_to_recovery_to_a19_body(self):
        diagnosis = diagnose_route_overload(
            {"incident_id": "inc_123456", "metric_id": "metric_123456",
             "sample_count": 30, "queue_depth": 40, "internal_p95_ms": 4100},
            lambda request: {"cause": "capacity", "reason": "internal queue",
                             "evidence_refs": [request["metric_id"]]},
        )

        def judge(request):
            self.assertEqual(self.a18["not_allowed"], request["not_allowed"])
            return {"decision": "select", "action": "bounded_queue_adjust",
                    "reason": "queue is saturated", "stop_condition": "free text",
                    "evidence_refs": request["evidence_refs"]}

        proposal = propose_from_a18(diagnosis, self.a18, judge)
        body = build_a19_select_payload(diagnosis, self.a18, proposal)
        self.assertEqual("select", body["decision"])
        self.assertEqual(["metric_123456"], body["evidence_refs"])
        self.assertEqual(self.a18["not_allowed"], body["rejected_actions"])
        self.proposal["rejected_actions"] = [
            {"action": "invented_action", "reason": "unsupported"}]
        with self.assertRaises(ValueError):
            self.build()


if __name__ == "__main__":
    unittest.main()
