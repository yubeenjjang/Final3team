"""Offline A18-to-Recovery adapter checks."""

import unittest

from agents.healing_contract import normalize_a18_policy, propose_from_a18
from agents.roles.diagnosis import diagnose_route_overload


class HealingContractTests(unittest.TestCase):
    def setUp(self):
        self.a18 = {"incident_id": "inc_123456", "policy_version": "policy-v1",
                    "allowed": [{"action": "singleflight_enable"},
                                {"action": "safe_degrade"}],
                    "active_actions": [],
                    "limits": {"max_attempts_per_incident": 3,
                               "attempts_used": 1, "max_active_actions": 1}}

    def test_r1_excluded_without_independent_toggle(self):
        result = normalize_a18_policy(self.a18, incident_id="inc_123456")
        self.assertEqual(["safe_degrade"], result["allowed"])
        self.assertEqual(2, result["remaining_attempts"])
        enabled = normalize_a18_policy(self.a18, incident_id="inc_123456",
                                       independent_singleflight_toggle=True)
        self.assertIn("singleflight_enable", enabled["allowed"])

    def test_active_action_exhausts_concurrent_budget(self):
        self.a18["active_actions"] = [{"action": "safe_degrade"}]
        result = normalize_a18_policy(self.a18, incident_id="inc_123456")
        self.assertEqual(0, result["remaining_attempts"])

    def test_rejects_mismatch_and_malformed_limits(self):
        with self.assertRaises(ValueError):
            normalize_a18_policy(self.a18, incident_id="inc_other")
        self.a18["limits"]["attempts_used"] = 4
        with self.assertRaises(ValueError):
            normalize_a18_policy(self.a18, incident_id="inc_123456")

    def test_rejects_conflicting_or_malformed_denied_actions(self):
        self.a18["not_allowed"] = [{"action": "singleflight_enable",
                                    "reason": "missing toggle"}]
        with self.assertRaises(ValueError):
            normalize_a18_policy(self.a18, incident_id="inc_123456")
        self.a18["not_allowed"] = [{"action": {"bad": "shape"}, "reason": "x"}]
        with self.assertRaises(ValueError):
            normalize_a18_policy(self.a18, incident_id="inc_123456")

    def test_a18_handoff_distinguishes_duplicate_and_unique_requests(self):
        def diagnosis_for(ratio):
            return diagnose_route_overload(
                {"incident_id": "inc_123456", "metric_id": "metric_1",
                 "sample_count": 30, "duplicate_ratio": ratio,
                 "internal_p95_ms": 4100, "upstream_p95_ms": 300},
                lambda request: {"cause": "duplicate_work", "reason": "internal work",
                                 "evidence_refs": [request["metric_id"]]},
            )

        def judge(request):
            return {"decision": "select", "action": "singleflight_enable",
                    "reason": "same key", "stop_condition": "completion worsens",
                    "evidence_refs": request["evidence_refs"]}

        duplicate = diagnosis_for(0.8)
        selected = propose_from_a18(
            duplicate, self.a18, judge, independent_singleflight_toggle=True)
        self.assertEqual("select", selected["decision"])
        self.assertEqual("singleflight_enable", selected["action"])
        self.assertEqual("policy-v1", selected["policy_version"])

        unique_diagnosis = diagnosis_for(0.1)
        self.assertEqual("defer", unique_diagnosis["decision"])
        self.assertEqual("unsupported_cause", unique_diagnosis["reason"])
        unique = propose_from_a18(
            unique_diagnosis, self.a18, judge,
            independent_singleflight_toggle=True)
        self.assertEqual("defer", unique["decision"])
        self.assertEqual("invalid_handoff", unique["reason"])

        no_toggle = propose_from_a18(duplicate, self.a18, judge)
        self.assertEqual("defer", no_toggle["decision"])
        self.assertEqual("invalid_or_forbidden_action", no_toggle["reason"])

    def test_denied_actions_reach_recovery_judge_and_proposal(self):
        self.a18["not_allowed"] = [{"action": "fallback_provider_switch",
                                    "reason": "upstream is healthy"}]
        diagnosis = {"incident_id": "inc_123456", "decision": "diagnosed",
                     "cause": "capacity", "facts": {"queue_depth": 40},
                     "evidence_refs": ["metric_1"]}

        def judge(request):
            self.assertEqual(self.a18["not_allowed"], request["not_allowed"])
            return {"decision": "select", "action": "safe_degrade",
                    "reason": "valid route unavailable",
                    "evidence_refs": request["evidence_refs"]}

        result = propose_from_a18(diagnosis, self.a18, judge)
        self.assertEqual("select", result["decision"])
        self.assertEqual(self.a18["not_allowed"], result["rejected_actions"])

    def test_a18_handoff_never_calls_judge_on_exhausted_or_mismatched_policy(self):
        diagnosis = {"incident_id": "inc_123456", "decision": "diagnosed",
                     "cause": "duplicate_work", "facts": {"duplicate_ratio": 0.8},
                     "evidence_refs": ["metric_1"]}
        self.a18["limits"]["attempts_used"] = 3
        deferred = propose_from_a18(
            diagnosis, self.a18, lambda _: self.fail("judge should not run"))
        self.assertEqual("budget_exhausted", deferred["reason"])
        self.a18["incident_id"] = "inc_other"
        with self.assertRaises(ValueError):
            propose_from_a18(diagnosis, self.a18, lambda _: self.fail("judge should not run"))


if __name__ == "__main__":
    unittest.main()
