"""Repeated W28 evidence keeps failures and token usage visible."""

import unittest

from agents.check_reflection_repeat import run_repeats


class ReflectionRepeatTests(unittest.TestCase):
    def test_fixed_persistent_and_normal_cases_remain_separate(self):
        calls = []

        def judge(context):
            calls.append(context)
            return {"decision": "recheck", "reason": context["first_issue"],
                    "explanation": "원래 조건으로 다시 확인합니다.",
                    "usage": {"total_tokens": 10}}

        result = run_repeats(2, judge, cases=(
            "mismatch_fixed", "mismatch_persistent", "valid_first"), model="test-model")

        self.assertTrue(result["all_passed"])
        self.assertEqual(len(calls), 4)
        self.assertEqual(result["summary"]["mismatch_fixed"]["improved_valid_answer"], 2)
        self.assertEqual(result["summary"]["mismatch_persistent"]["outcomes"], {"unavailable": 2})
        self.assertEqual(result["summary"]["valid_first"]["model_calls"], 0)
        self.assertEqual(result["summary"]["mismatch_fixed"]["total_tokens"], 20)

    def test_rejects_unbounded_or_unknown_runs(self):
        for repeats in (0, 6):
            with self.assertRaises(ValueError):
                run_repeats(repeats, lambda _: {})
        with self.assertRaises(ValueError):
            run_repeats(1, lambda _: {}, cases=("unknown",))


if __name__ == "__main__":
    unittest.main()
