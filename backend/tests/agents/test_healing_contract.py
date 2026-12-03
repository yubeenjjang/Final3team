"""Offline A18-to-Recovery adapter checks."""

import unittest

from agents.healing_contract import normalize_a18_policy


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


if __name__ == "__main__":
    unittest.main()
