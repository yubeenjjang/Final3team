"""Check the real-model adapter's request and its safe failure path."""

import json
import unittest
from io import BytesIO

from agents.crowd_reflection_model import generate_crowd_reflection
from agents.crowd_recheck import run_crowd_recheck
from tests.agents.test_crowd_recheck import FESTIVAL, NOW, crowd

class _Response(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class CrowdReflectionModelTests(unittest.TestCase):
    def test_model_recheck_decision_reaches_same_area(self):
        captured = {}

        def fake_open(request, timeout):
            captured["payload"] = json.loads(request.data)
            captured["timeout"] = timeout
            decision = {"decision": "recheck", "reason": "stale",
                        "explanation": "같은 구역을 한 번 더 확인합니다."}
            body = {"status": "completed", "model": "gpt-6.2-sol", "usage": {"total_tokens": 40},
                    "output": [{"type": "message", "content": [
                        {"type": "output_text", "text": json.dumps(decision)}]}]}
            return _Response(json.dumps(body).encode())

        responses = iter([crowd(50), crowd(5)])
        result, record = run_crowd_recheck(
            lambda *_: next(responses), FESTIVAL, now=NOW,
            judge=lambda context: generate_crowd_reflection(
                context, api_key="test-only", urlopen=fake_open),
        )
        self.assertEqual(result.outcome, "answered")
        self.assertEqual(record["tool_calls"], 2)
        self.assertEqual(record["judgment"]["usage"]["total_tokens"], 40)
        self.assertFalse(captured["payload"]["store"])
        self.assertEqual(captured["timeout"], 20)
        model_context = json.loads(captured["payload"]["input"][1]["content"])
        self.assertEqual(model_context["area_code"], "POI091")
        self.assertEqual(model_context["as_of"], NOW.isoformat())
        self.assertNotIn("issue", model_context)
        self.assertNotIn("test-only", json.dumps(captured["payload"]))

    def test_invalid_model_output_abstains_without_recheck(self):
        def fake_open(_request, _timeout):
            body = {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({"decision": "recheck", "reason": "unknown",
                                                         "explanation": "wrong"})}]}]}
            return _Response(json.dumps(body).encode())

        calls = []

        def tool(*_):
            calls.append(1)
            return crowd(50)

        result, record = run_crowd_recheck(
            tool, FESTIVAL, now=NOW,
            judge=lambda context: generate_crowd_reflection(
                context, api_key="test-only", urlopen=fake_open),
        )
        self.assertEqual(result.outcome, "unavailable")
        self.assertEqual(record["tool_calls"], 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("judge_unavailable", record["trace"])

    def test_transport_failure_abstains_without_recheck(self):
        calls = []

        def tool(*_):
            calls.append(1)
            return crowd(50)

        def failed_open(*_args, **_kwargs):
            raise TimeoutError("model timeout")

        result, record = run_crowd_recheck(
            tool, FESTIVAL, now=NOW,
            judge=lambda context: generate_crowd_reflection(
                context, api_key="test-only", urlopen=failed_open),
        )
        self.assertEqual(result.outcome, "unavailable")
        self.assertEqual(record["tool_calls"], 1)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
