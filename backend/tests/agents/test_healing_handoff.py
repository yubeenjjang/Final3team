"""Contract tests for proposed agent judgments; no action is executed."""

import unittest

from agents.roles.diagnosis import diagnose_route_overload
from agents.roles.recovery import propose_route_recovery


class HealingHandoffTests(unittest.TestCase):
    def setUp(self):
        self.policy = {"policy_version": "w48-v1", "allowed": ["singleflight_enable"],
                       "remaining_attempts": 3, "independent_singleflight_toggle": True}

    def _diagnose(self, ratio):
        incident = {"incident_id": "inc-1", "metric_id": "metric-1",
                    "sample_count": 30, "duplicate_ratio": ratio,
                    "internal_p95_ms": 4100, "upstream_p95_ms": 300,
                    "private_address": "must-not-cross-boundary"}

        def judge(request):
            self.assertNotIn("private_address", request["facts"])
            return {"cause": "duplicate_work", "reason": "internal duplicate work",
                    "evidence_refs": ["metric-1"]}

        return diagnose_route_overload(incident, judge)

    @staticmethod
    def _select(request):
        return {"decision": "select", "action": "singleflight_enable",
                "reason": "same route key", "stop_condition": "valid completion worsens",
                "evidence_refs": request["evidence_refs"]}

    def test_repeated_keys_select_only_with_independent_toggle(self):
        diagnosis = self._diagnose(0.8)
        self.assertEqual("diagnosed", diagnosis["decision"])
        proposal = propose_route_recovery(diagnosis, self.policy, self._select)
        self.assertEqual("select", proposal["decision"])
        self.assertEqual("singleflight_enable", proposal["action"])
        policy_without_toggle = {**self.policy, "independent_singleflight_toggle": False}
        rejected = propose_route_recovery(diagnosis, policy_without_toggle, self._select)
        self.assertEqual("defer", rejected["decision"])

    def test_unique_keys_reject_singleflight(self):
        diagnosis = self._diagnose(0.1)
        self.assertEqual("defer", diagnosis["decision"])
        self.assertEqual("unsupported_cause", diagnosis["reason"])
        proposal = propose_route_recovery(
            diagnosis, self.policy, lambda _: self.fail("recovery should not run"))
        self.assertEqual("invalid_handoff", proposal["reason"])

    def test_model_can_defer_without_a_proposal(self):
        diagnosis = self._diagnose(0.8)
        proposal = propose_route_recovery(diagnosis, self.policy, lambda request: {
            "decision": "defer", "action": None, "reason": "unique keys need another action",
            "evidence_refs": request["evidence_refs"]})
        self.assertEqual("defer", proposal["decision"])
        self.assertEqual("unique keys need another action", proposal["reason"])

    def test_uses_only_observed_numeric_baseline_from_complete_window(self):
        incident = {"incident_id": "inc-1", "metric_id": "metric-1", "sample_count": 54,
                    "internal_p95_ms": 4100, "upstream_p95_ms": 200}
        baseline = {"complete": True, "offered_requests": 60, "p95_ms": 1760,
                    "internal_p95_ms": 1560, "upstream_p95_ms": 200, "inflight_max": 4,
                    "valid_completed_rate": 1.0, "error_rate": False, "queue_depth_max": None,
                    "metric_ids": ["private-ref"], "private_address": "not sent"}
        expected = {key: baseline[key] for key in (
            "offered_requests", "p95_ms", "internal_p95_ms", "upstream_p95_ms",
            "inflight_max", "valid_completed_rate",
        )}

        for values, reference in (
            (baseline, expected),
            ({**baseline, "complete": False}, None),
            ({**baseline, "offered_requests": 0}, None),
            ({**baseline, "p95_ms": None}, None),
            (None, None),
        ):
            with self.subTest(reference=reference):
                seen = []
                def judge(request):
                    seen.append(request["facts"])
                    return {"cause": "capacity", "reason": "higher internal latency", "evidence_refs": ["metric-1"]}

                result = diagnose_route_overload({**incident, "baseline_30s": values}, judge)
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0].get("baseline_30s"), reference)
                self.assertEqual(result["facts"], seen[0])
                self.assertEqual(result["evidence_refs"], ["metric-1"])

    def test_insufficient_sample_does_not_call_judge(self):
        result = diagnose_route_overload(
            {"incident_id": "inc-1", "metric_id": "metric-1", "sample_count": 29},
            lambda _: self.fail("judge should not run"))
        self.assertEqual("insufficient_sample", result["reason"])

    def test_uncertain_cause_defers_without_recovery_model(self):
        diagnosis = {"incident_id": "inc-1", "decision": "diagnosed",
                     "cause": "uncertain", "facts": {"duplicate_ratio": 0.1},
                     "evidence_refs": ["metric-1"]}
        result = propose_route_recovery(
            diagnosis, self.policy, lambda _: self.fail("judge should not run"))
        self.assertEqual("defer", result["decision"])
        self.assertEqual("cause_uncertain", result["reason"])
        self.assertIsNone(result["action"])

    def test_judge_error_or_forbidden_action_defers(self):
        diagnosis = self._diagnose(0.8)

        def broken(_):
            raise TimeoutError()

        self.assertEqual("judge_unavailable",
                         propose_route_recovery(diagnosis, self.policy, broken)["reason"])
        forbidden = lambda request: {"decision": "select", "action": "rollback",
                                     "evidence_refs": request["evidence_refs"]}
        self.assertEqual("invalid_or_forbidden_action",
                         propose_route_recovery(diagnosis, self.policy, forbidden)["reason"])


if __name__ == "__main__":
    unittest.main()
