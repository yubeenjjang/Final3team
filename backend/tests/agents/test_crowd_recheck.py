"""Rehearse stale crowd handling with injected responses, not live CityData."""

import unittest
from datetime import datetime, timedelta, timezone

from agents.crowd_recheck import run_crowd_recheck

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone(timedelta(hours=9)))
FESTIVAL = "fst_123456"


def crowd(minutes_old, *, area="POI091", status="ok"):
    return {"ok": True, "is_mock": True, "data": {
        "festival_id": FESTIVAL, "status": status, "source": "seoul_citydata",
        "coverage": {"scope": "seoul_only", "supported": True},
        "areas": [{"area_code": area, "area_name": "남산공원", "congest_level": "여유",
                   "observed_at": (NOW - timedelta(minutes=minutes_old)).isoformat()}],
    }}


class CrowdRecheckTests(unittest.TestCase):
    def run_case(self, responses, *, judge=None, clock=None):
        calls = []

        def tool(name, args):
            calls.append((name, args))
            value = responses[len(calls) - 1]
            if isinstance(value, Exception):
                raise value
            return value

        result, record = run_crowd_recheck(
            tool, FESTIVAL, now=NOW,
            judge=judge or (lambda _: {"decision": "recheck", "reason": "stale"}),
            **({"clock": clock} if clock else {}),
        )
        self.assertLessEqual(len(calls), 4)
        self.assertTrue(all(name == "get_crowd" and args == {"festival_id": FESTIVAL}
                            for name, args in calls))
        return result, record, calls

    def test_fresher_same_area_can_answer_with_mock_label(self):
        result, record, calls = self.run_case([crowd(50), crowd(5)])
        self.assertEqual(result.outcome, "answered")
        self.assertEqual(record["tool_calls"], 2)
        self.assertIn("recheck_verified", record["trace"])
        self.assertIn("모의 데이터", result.answer)
        self.assertEqual(result.evidence[0]["area_code"], "POI091")
        self.assertEqual(len(calls), 2)

    def test_repeated_timestamp_stops_safely(self):
        result, record, _ = self.run_case([crowd(50), crowd(50)])
        self.assertEqual(result.outcome, "unavailable")
        self.assertNotIn("여유", result.answer)
        self.assertEqual(record["tool_calls"], 2)

    def test_other_area_cannot_replace_stale_evidence(self):
        result, _, _ = self.run_case([crowd(50), crowd(5, area="POI999")])
        self.assertEqual(result.outcome, "unavailable")

    def test_failed_recheck_and_model_abstention(self):
        failed, _, _ = self.run_case([crowd(50), TimeoutError()])
        self.assertEqual(failed.outcome, "unavailable")
        abstained, record, calls = self.run_case(
            [crowd(50)], judge=lambda _: {"decision": "abstain", "reason": "stale"})
        self.assertEqual(abstained.outcome, "unavailable")
        self.assertEqual(record["tool_calls"], 1)
        self.assertEqual(len(calls), 1)

    def test_late_fresh_response_is_discarded(self):
        ticks = iter([0.0, 0.1, 0.2, 0.3, 30.1])
        result, record, _ = self.run_case([crowd(50), crowd(5)], clock=lambda: next(ticks))
        self.assertEqual(result.outcome, "unavailable")
        self.assertIn("budget_exceeded", record["trace"])


if __name__ == "__main__":
    unittest.main()
