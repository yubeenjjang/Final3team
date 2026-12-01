"""Opt-in stale recheck inside the existing Festival LangGraph."""

import unittest
from datetime import datetime, timedelta, timezone

from agents.festival_graph import run_festival_graph
from agents.roles.festival import FestivalRequest

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone(timedelta(hours=9)))
FESTIVAL = "fst_123456"
JUDGE = lambda _: {"decision": "recheck", "reason": "stale", "explanation": "same area"}


def crowd(minutes_old, *, area="POI091"):
    return {"ok": True, "is_mock": True, "data": {
        "festival_id": FESTIVAL, "status": "stale" if minutes_old > 45 else "ok",
        "source": "seoul_citydata", "coverage": {"scope": "seoul_only", "supported": True},
        "areas": [{"area_code": area, "area_name": "남산공원", "congest_level": "여유",
                   "observed_at": (NOW - timedelta(minutes=minutes_old)).isoformat()}],
    }}


class FestivalCrowdRecheckGraphTests(unittest.TestCase):
    def test_crowd_only_rechecks_once(self):
        calls = []

        def tool(name, args):
            calls.append((name, dict(args)))
            return crowd(50 if len(calls) == 1 else 5)

        result = run_festival_graph(tool, FestivalRequest("crowd", festival_id=FESTIVAL),
                                    crowd_judge=JUDGE, crowd_now=lambda: NOW)
        self.assertEqual(result.outcome, "answered")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls, [("get_crowd", {"festival_id": FESTIVAL}),
                                 ("get_crowd", {"festival_id": FESTIVAL, "recheck": True})])

    def test_one_recheck_stops_if_newer_value_is_still_stale(self):
        values = iter([crowd(70), crowd(50)])
        result = run_festival_graph(lambda *_: next(values),
                                    FestivalRequest("crowd", festival_id=FESTIVAL),
                                    crowd_judge=JUDGE, crowd_now=lambda: NOW)
        self.assertEqual(result.outcome, "unavailable")
        self.assertEqual(len(result.used_tools), 2)
        self.assertIn("recheck_crowd", result.transitions)
        self.assertNotIn("남산공원", result.answer)
        self.assertNotIn("출처 seoul_citydata", result.answer)
        self.assertEqual(result.reflection["reason"], "stale")

    def test_composite_keeps_detail_and_four_call_ceiling(self):
        calls = []
        item = {"festival_id": FESTIVAL, "name": "한국춤", "source": "tourapi",
                "last_synced_at": NOW.isoformat()}

        def tool(name, args):
            calls.append(name)
            if name == "search_festivals":
                return {"ok": True, "data": {"items": [item]}}
            if name == "get_festival":
                return {"ok": True, "data": {**item, "venue_name": "남산골한옥마을"}}
            return crowd(50 if calls.count("get_crowd") == 1 else 5)

        result = run_festival_graph(
            tool, FestivalRequest("search_detail_crowd", select_first=True),
            crowd_judge=JUDGE, crowd_now=lambda: NOW,
        )
        self.assertEqual(result.outcome, "answered")
        self.assertEqual(calls, ["search_festivals", "get_festival", "get_crowd", "get_crowd"])
        self.assertIn("남산골한옥마을", result.answer)
        self.assertIn("남산공원", result.answer)

    def test_repeated_value_keeps_partial_detail(self):
        item = {"festival_id": FESTIVAL, "name": "한국춤", "source": "tourapi",
                "last_synced_at": NOW.isoformat()}

        def tool(name, _args):
            if name == "search_festivals":
                return {"ok": True, "data": {"items": [item]}}
            if name == "get_festival":
                return {"ok": True, "data": {**item, "venue_name": "남산골한옥마을"}}
            return crowd(50)

        result = run_festival_graph(
            tool, FestivalRequest("search_detail_crowd", select_first=True),
            crowd_judge=JUDGE, crowd_now=lambda: NOW,
        )
        self.assertEqual(result.outcome, "partial")
        self.assertIn("남산골한옥마을", result.answer)
        self.assertIn("혼잡은 확인할 수 없습니다", result.answer)
        self.assertNotIn("여유", result.answer)

    def test_judge_failure_stops_before_second_call(self):
        calls = []

        def tool(*_):
            calls.append(1)
            return crowd(50)

        result = run_festival_graph(
            tool, FestivalRequest("crowd", festival_id=FESTIVAL),
            crowd_judge=lambda _: (_ for _ in ()).throw(TimeoutError()), crowd_now=lambda: NOW,
        )
        self.assertEqual(result.outcome, "unavailable")
        self.assertEqual(len(calls), 1)

    def test_call_limit_after_earlier_retry_does_not_recheck(self):
        calls = []
        item = {"festival_id": FESTIVAL, "name": "한국춤", "source": "tourapi",
                "last_synced_at": NOW.isoformat()}

        def tool(name, _args):
            calls.append(name)
            if name == "search_festivals":
                return {"ok": True, "data": {"items": [item]}}
            if name == "get_festival" and calls.count("get_festival") == 1:
                return {"ok": False, "error": {"code": "TOOL_TIMEOUT", "retryable": True}}
            if name == "get_festival":
                return {"ok": True, "data": {**item, "venue_name": "남산골한옥마을"}}
            return crowd(50)

        result = run_festival_graph(
            tool, FestivalRequest("search_detail_crowd", select_first=True),
            crowd_judge=JUDGE, crowd_now=lambda: NOW,
        )
        self.assertEqual(calls, ["search_festivals", "get_festival", "get_festival", "get_crowd"])
        self.assertEqual(result.outcome, "partial")
        self.assertIn("남산골한옥마을", result.answer)
        self.assertNotIn("여유", result.answer)
        self.assertEqual(len(result.used_tools), 4)

    def test_recheck_source_failure_does_not_retry_or_answer_stale_value(self):
        calls = []

        def tool(*_):
            calls.append(1)
            if len(calls) == 1:
                return crowd(50)
            return {"ok": False, "is_mock": True,
                    "error": {"code": "SOURCE_RESULT_ERROR", "retryable": True}}

        result = run_festival_graph(
            tool, FestivalRequest("crowd", festival_id=FESTIVAL),
            crowd_judge=JUDGE, crowd_now=lambda: NOW,
        )
        self.assertEqual(result.outcome, "unavailable")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(result.used_tools), 2)
        self.assertEqual(result.used_tools[-1]["error_code"], "SOURCE_RESULT_ERROR")
        self.assertIn("recheck_unavailable", result.transitions)
        self.assertNotIn("여유", result.answer)


if __name__ == "__main__":
    unittest.main()
