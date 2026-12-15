"""Offline safety boundary for the Diagnosis to A19 candidate path."""

import unittest

from agents.healing_flow import prepare_route_recovery_candidate
from agents.roles.diagnosis import diagnose_route_overload
from agents.roles.recovery import propose_route_recovery


class HealingFlowTests(unittest.TestCase):
    def setUp(self):
        self.incident = {"incident_id": "inc-1", "metric_id": "metric-1",
                         "sample_count": 30, "duplicate_ratio": 0.1}
        self.policy = {"incident_id": "inc-1", "policy_version": "v1",
                       "allowed": [{"action": "bounded_queue_adjust"}],
                       "not_allowed": [], "active_actions": [],
                       "limits": {"max_attempts_per_incident": 2,
                                  "attempts_used": 0, "max_active_actions": 1}}

    @staticmethod
    def diagnose(request):
        return {"cause": "capacity", "reason": "queue growth",
                "evidence_refs": [request["metric_id"]]}

    @staticmethod
    def recover(request):
        return {"decision": "select", "action": "bounded_queue_adjust",
                "reason": "bounded queue capacity", "evidence_refs": request["evidence_refs"]}

    def run_flow(self, *, incident=None, first=None, current=None,
                 diagnosis_judge=None, recovery_judge=None):
        return prepare_route_recovery_candidate(
            self.incident if incident is None else incident,
            self.policy if first is None else first,
            self.policy if current is None else current,
            self.diagnose if diagnosis_judge is None else diagnosis_judge,
            self.recover if recovery_judge is None else recovery_judge)

    def test_valid_candidate_contains_only_checked_a19_body(self):
        result = self.run_flow()
        self.assertEqual("candidate", result["decision"])
        self.assertEqual({"decision": "select", "action": "bounded_queue_adjust",
                          "reasons": ["bounded queue capacity"],
                          "rejected_actions": [], "evidence_refs": ["metric-1"]},
                         result["a19_body"])

    def test_insufficient_sample_skips_both_judges(self):
        result = self.run_flow(
            incident={**self.incident, "sample_count": 29},
            diagnosis_judge=lambda _: self.fail("diagnosis judge called"),
            recovery_judge=lambda _: self.fail("recovery judge called"))
        self.assertEqual("insufficient_sample", result["reason"])
        self.assertIsNone(result["a19_body"])

    def test_judge_failure_and_invalid_shape_defer(self):
        def broken(_):
            raise TimeoutError()
        for kwargs, reason in (({"diagnosis_judge": broken}, "judge_unavailable"),
                               ({"recovery_judge": broken}, "judge_unavailable"),
                               ({"diagnosis_judge": lambda _: {"cause": []}},
                                "invalid_judgment")):
            with self.subTest(reason=reason):
                result = self.run_flow(**kwargs)
                self.assertEqual("defer", result["decision"])
                self.assertEqual(reason, result["reason"])
                self.assertIsNone(result["a19_body"])

    def test_invalid_a18_and_forbidden_action_defer(self):
        wrong_incident = {**self.policy, "incident_id": "inc-other"}
        result = self.run_flow(first=wrong_incident,
                               recovery_judge=lambda _: self.fail("judge called"))
        self.assertEqual("invalid_a18", result["reason"])
        self.assertIsNone(result["a19_body"])
        result = self.run_flow(recovery_judge=lambda request: {
            "decision": "select", "action": "rollback",
            "evidence_refs": request["evidence_refs"]})
        self.assertEqual("invalid_or_forbidden_action", result["reason"])
        self.assertIsNone(result["a19_body"])

    def test_policy_change_or_budget_exhaustion_blocks_body(self):
        changed = {**self.policy, "policy_version": "v2"}
        exhausted = {**self.policy, "limits": {**self.policy["limits"],
                                                "attempts_used": 2}}
        for current in (changed, exhausted):
            with self.subTest(current=current):
                result = self.run_flow(current=current)
                self.assertEqual("a18_recheck_rejected", result["reason"])
                self.assertIsNone(result["a19_body"])

    def test_action_removed_between_judgment_and_recheck_blocks_body(self):
        current = {**self.policy, "allowed": [],
                   "not_allowed": [{"action": "bounded_queue_adjust",
                                    "reason": "operator disabled this action"}]}
        result = self.run_flow(current=current)
        self.assertEqual("defer", result["decision"])
        self.assertEqual("a18_recheck_rejected", result["reason"])
        self.assertEqual("select", result["proposal"]["decision"])
        self.assertIsNone(result["a19_body"])

    def test_new_active_action_blocks_body_even_when_policy_version_is_unchanged(self):
        current = {**self.policy, "active_actions": [{"action": "valid_cache_serve"}]}
        result = self.run_flow(current=current)
        self.assertEqual("defer", result["decision"])
        self.assertEqual("a18_recheck_rejected", result["reason"])
        self.assertIsNone(result["a19_body"])

    def test_recovery_evidence_mismatch_never_builds_body(self):
        result = self.run_flow(recovery_judge=lambda _: {
            "decision": "select", "action": "bounded_queue_adjust",
            "reason": "queue is saturated", "evidence_refs": ["metric-other"]})
        self.assertEqual("defer", result["decision"])
        self.assertEqual("invalid_or_forbidden_action", result["reason"])
        self.assertIsNone(result["a19_body"])

    def test_exhausted_initial_budget_skips_recovery_judge(self):
        exhausted = {**self.policy, "limits": {**self.policy["limits"],
                                                "attempts_used": 2}}
        result = self.run_flow(first=exhausted,
                               recovery_judge=lambda _: self.fail("recovery judge called"))
        self.assertEqual("defer", result["decision"])
        self.assertEqual("budget_exhausted", result["reason"])
        self.assertIsNone(result["a19_body"])

    def test_unhashable_diagnosis_cause_defers(self):
        diagnosis = {"incident_id": "inc-1", "decision": "diagnosed",
                     "cause": [], "evidence_refs": ["metric-1"]}
        result = propose_route_recovery(
            diagnosis, {"policy_version": "v1", "allowed": [],
                        "remaining_attempts": 1},
            lambda _: self.fail("judge called"))
        self.assertEqual("invalid_handoff", result["reason"])


if __name__ == "__main__":
    unittest.main()
