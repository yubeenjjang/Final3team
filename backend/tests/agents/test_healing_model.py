"""Offline model contract tests; no external model is called."""

import io
import json
import unittest

from agents.healing_model import generate_diagnosis, generate_recovery
from agents.roles.diagnosis import diagnose_route_overload
from agents.roles.recovery import propose_route_recovery


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _fake_reply(result, seen):
    def urlopen(req, timeout):
        seen.append((json.loads(req.data), timeout))
        return _Response(json.dumps({"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text",
                                         "text": json.dumps(result)}]}]}).encode())
    return urlopen


class HealingModelTests(unittest.TestCase):
    def test_diagnosis_to_recovery_uses_structured_model_decisions(self):
        seen = []
        diagnosis_reply = {"cause": "duplicate_work", "reason": "high duplicate ratio",
                           "evidence_refs": ["metric-1"]}
        recovery_reply = {"decision": "select", "action": "singleflight_enable",
                          "reason": "same-key work", "stop_condition": "valid completion worsens",
                          "evidence_refs": ["metric-1"]}
        incident = {"incident_id": "inc-1", "metric_id": "metric-1", "sample_count": 30,
                    "duplicate_ratio": 0.8, "internal_p95_ms": 4100,
                    "upstream_p95_ms": 300, "route_body": "private"}
        diagnosis = diagnose_route_overload(incident, lambda context: generate_diagnosis(
            context, api_key="test-key", urlopen=_fake_reply(diagnosis_reply, seen)))
        policy = {"policy_version": "w48-v1", "allowed": ["singleflight_enable"],
                  "remaining_attempts": 1, "independent_singleflight_toggle": True}
        proposal = propose_route_recovery(diagnosis, policy, lambda context: generate_recovery(
            context, api_key="test-key", urlopen=_fake_reply(recovery_reply, seen)))
        self.assertEqual("select", proposal["decision"])
        self.assertEqual(2, len(seen))
        self.assertTrue(all(payload["store"] is False and timeout == 10
                            and payload["text"]["format"]["strict"]
                            for payload, timeout in seen))
        self.assertNotIn("route_body", json.dumps([payload for payload, _ in seen]))

    def test_bad_evidence_or_forbidden_action_defers(self):
        incident = {"incident_id": "inc-1", "metric_id": "metric-1", "sample_count": 30}
        bad = {"cause": "duplicate_work", "reason": "x", "evidence_refs": ["other"]}
        result = diagnose_route_overload(incident, lambda context: generate_diagnosis(
            context, api_key="test-key", urlopen=_fake_reply(bad, [])))
        self.assertEqual("judge_unavailable", result["reason"])

    def test_model_defer_is_normal_outcome(self):
        diagnosis = {"incident_id": "inc-2", "decision": "diagnosed",
                     "cause": "uncertain", "facts": {"duplicate_ratio": 0.1},
                     "evidence_refs": ["metric-2"]}
        policy = {"policy_version": "w48-v1", "allowed": ["singleflight_enable"],
                  "remaining_attempts": 1, "independent_singleflight_toggle": True}
        reply = {"decision": "defer", "action": None, "reason": "cause unclear",
                 "stop_condition": "", "evidence_refs": ["metric-2"]}
        result = propose_route_recovery(diagnosis, policy, lambda context: generate_recovery(
            context, api_key="test-key", urlopen=_fake_reply(reply, [])))
        self.assertEqual("defer", result["decision"])
        self.assertEqual("cause unclear", result["reason"])

        diagnosis = {"incident_id": "inc-1", "decision": "diagnosed",
                     "cause": "duplicate_work", "facts": {"duplicate_ratio": 0.8},
                     "evidence_refs": ["metric-1"]}
        policy = {"policy_version": "w48-v1", "allowed": ["singleflight_enable"],
                  "remaining_attempts": 1, "independent_singleflight_toggle": True}
        forbidden = {"decision": "select", "action": "rollback", "reason": "x",
                     "stop_condition": "x", "evidence_refs": ["metric-1"]}
        result = propose_route_recovery(diagnosis, policy, lambda context: generate_recovery(
            context, api_key="test-key", urlopen=_fake_reply(forbidden, [])))
        self.assertEqual("judge_unavailable", result["reason"])


if __name__ == "__main__":
    unittest.main()
