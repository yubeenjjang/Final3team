"""Offline model contract tests; no external model is called."""

import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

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
    def test_internal_delay_with_normal_current_upstream_can_safely_abstain(self):
        from agents.healing_flow import prepare_route_recovery_candidate
        seen = []
        incident = {"incident_id": "inc-spill", "metric_id": "metric-spill", "sample_count": 40,
                    "internal_p95_ms": 6700, "upstream_p95_ms": 55, "upstream_status": "normal"}
        policy = {"incident_id": "inc-spill", "policy_version": "v1",
                  "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
                  "active_actions": [], "limits": {"max_active_actions": 1,
                  "max_attempts_per_incident": 3, "attempts_used": 0}}
        reply = {"cause": "uncertain", "reason": "previous windows unavailable",
                 "evidence_refs": ["metric-spill"]}
        result = prepare_route_recovery_candidate(
            incident, policy, policy,
            lambda context: generate_diagnosis(context, api_key="fixture",
                urlopen=_fake_reply(reply, seen)),
            lambda _: self.fail("uncertain cause must not invoke Recovery"))
        self.assertEqual("cause_uncertain", result["reason"])
        self.assertIsNone(result["a19_body"])
        prompt = seen[0][0]["input"][0]["content"]
        self.assertIn("직전 창 이력이 없거나", prompt)
        self.assertIn("내부 p95 상승만으로", prompt)
        self.assertIn("정상 상태가 보장된 기준값이 아닙니다", prompt)
        self.assertIn("집계 방식이 달라", prompt)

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
        self.assertTrue(all(payload["store"] is False and 0 < timeout <= 8
                            and payload["text"]["format"]["strict"]
                            for payload, timeout in seen))
        self.assertNotIn("route_body", json.dumps([payload for payload, _ in seen]))

    def test_bad_evidence_or_forbidden_action_defers(self):
        incident = {"incident_id": "inc-1", "metric_id": "metric-1", "sample_count": 30}
        bad = {"cause": "duplicate_work", "reason": "x", "evidence_refs": ["other"]}
        result = diagnose_route_overload(incident, lambda context: generate_diagnosis(
            context, api_key="test-key", urlopen=_fake_reply(bad, [])))
        self.assertEqual("judge_unavailable", result["reason"])

    def test_transient_model_failure_retries_once(self):
        seen = []
        reply = {"cause": "capacity", "reason": "queue grew",
                 "evidence_refs": ["metric-1"]}
        success = _fake_reply(reply, seen)
        calls = []

        def temporary_failure(req, timeout):
            calls.append(timeout)
            if len(calls) == 1:
                raise TimeoutError("temporary outage")
            return success(req, timeout)

        context = {"incident_id": "inc-1", "metric_id": "metric-1", "facts": {}}
        with patch("agents.healing_model.time.sleep") as sleep:
            self.assertEqual("capacity", generate_diagnosis(
                context, api_key="test-key", urlopen=temporary_failure)["cause"])
        self.assertEqual(2, len(calls))
        self.assertTrue(all(0 < timeout <= 8 for timeout in calls))
        sleep.assert_called_once_with(1)

    def test_repeated_failure_stops_after_two_calls(self):
        calls = []

        def unavailable(_req, timeout):
            calls.append(timeout)
            raise TimeoutError("temporary outage")

        context = {"incident_id": "inc-1", "metric_id": "metric-1", "facts": {}}
        with patch("agents.healing_model.time.sleep") as sleep:
            with self.assertRaises(TimeoutError):
                generate_diagnosis(context, api_key="test-key", urlopen=unavailable)
        self.assertEqual(2, len(calls))
        sleep.assert_called_once_with(1)

    def test_bad_request_is_not_retried(self):
        calls = []

        def rejected(_req, timeout):
            calls.append(timeout)
            raise HTTPError("https://api.openai.com/v1/responses", 400,
                            "bad request", {}, None)

        context = {"incident_id": "inc-1", "metric_id": "metric-1", "facts": {}}
        with patch("agents.healing_model.time.sleep") as sleep:
            with self.assertRaises(HTTPError):
                generate_diagnosis(context, api_key="test-key", urlopen=rejected)
        self.assertEqual(1, len(calls))
        sleep.assert_not_called()

    def test_response_after_stage_deadline_is_rejected(self):
        now = [0.0]
        calls = []
        reply = {"cause": "capacity", "reason": "queue grew",
                 "evidence_refs": ["metric-1"]}
        success = _fake_reply(reply, calls)

        def late_response(req, timeout):
            now[0] = 18.0
            return success(req, timeout)

        context = {"incident_id": "inc-1", "metric_id": "metric-1", "facts": {}}
        with (patch("agents.healing_model.time.monotonic", side_effect=lambda: now[0]),
              patch("agents.healing_model.time.sleep") as sleep):
            with self.assertRaisesRegex(TimeoutError, "deadline exceeded"):
                generate_diagnosis(context, api_key="test-key", urlopen=late_response)
        self.assertEqual(1, len(calls))
        sleep.assert_not_called()

    def test_model_defer_is_normal_outcome(self):
        diagnosis = {"incident_id": "inc-2", "decision": "diagnosed",
                     "cause": "capacity", "facts": {"duplicate_ratio": 0.1},
                     "evidence_refs": ["metric-2"]}
        policy = {"policy_version": "w48-v1", "allowed": ["bounded_queue_adjust"],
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
