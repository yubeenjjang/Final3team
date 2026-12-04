"""Exercise the real-API runner contract with an in-memory HTTP transport."""

import unittest
from unittest.mock import patch
from datetime import date
from urllib.parse import parse_qs, urlsplit

from agents.check_reflection_api_live import main, run_api_scenario
from agents.tools import FESTIVAL_TOOLS, ToolExecutor


DETAIL = {"is_mock": False, "festival_id": "fst_test_01", "name": "시험 축제",
          "region_code": "SEOUL", "event_status": "ongoing",
          "source": "tourapi", "last_synced_at": "2026-11-26T09:00:00+09:00",
          "start_date": "2026-11-01", "end_date": "2026-11-30",
          "venue_name": "시험 광장"}


class ReflectionApiLiveTests(unittest.TestCase):
    def test_named_candidate_uses_exact_name_and_original_filters(self):
        other = {**DETAIL, "festival_id": "fst_other_02", "name": "다른 축제"}
        requests = []
        def transport(request, _timeout):
            requests.append(request)
            if "/festivals?" in request.full_url:
                return 200, {}, {"is_mock": False, "items": [other, DETAIL], "total": 2}
            return 200, {}, DETAIL
        executor = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=transport)
        report = run_api_scenario(executor,
            lambda context: {"decision": "recheck", "reason": context["first_issue"]},
            as_of=date(2026, 11, 26), festival_name="시험 축제")
        self.assertTrue(report["passed"])
        self.assertEqual(report["festival_id"], DETAIL["festival_id"])
        query = parse_qs(urlsplit(requests[0].full_url).query)
        self.assertEqual(query["q"], ["시험 축제"])
        self.assertEqual(query["region"], ["SEOUL"])
        self.assertEqual(query["status"], ["ongoing"])

    def test_only_first_detail_id_is_injected(self):
        requests = []
        def transport(request, _timeout):
            requests.append(request)
            if "/festivals?" in request.full_url:
                return (200, {"X-Request-ID": "req_W28API001"},
                        {"is_mock": False, "items": [DETAIL], "total": 1})
            return 200, {"X-Request-ID": "req_W28API001"}, DETAIL
        executor = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=transport)
        report = run_api_scenario(executor,
            lambda context: {"decision": "recheck", "reason": context["first_issue"]},
            as_of=date(2026, 11, 26), model="fixed-judge")
        self.assertTrue(report["passed"])
        self.assertTrue(report["first_detail_id_fault_injected"])
        self.assertEqual(report["baseline"]["outcome"], "unavailable")
        self.assertEqual(report["evidence"][0]["festival_id"], "fst_test_01")
        self.assertEqual(len(requests), 5)  # setup search/detail + three graph calls
        self.assertTrue(all("F02_INJECTED" not in request.full_url for request in requests))
        self.assertTrue(all(call["is_mock"] is False for call in report["real_http_calls_after_setup"]))

    def test_failed_first_detail_does_not_claim_injection(self):
        def transport(request, _timeout):
            if "/festivals?" in request.full_url:
                return 200, {}, {"is_mock": False, "items": [DETAIL], "total": 1}
            transport.detail_calls += 1
            if transport.detail_calls == 2:
                return 503, {}, {"error": {"code": "TOOL_HTTP_ERROR"}}
            return 200, {}, DETAIL
        transport.detail_calls = 0
        executor = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=transport)
        report = run_api_scenario(executor,
            lambda *_: {"decision": "abstain", "reason": "source_missing"},
            as_of=date(2026, 11, 26))
        self.assertFalse(report["first_detail_id_fault_injected"])
        self.assertFalse(report["passed"])

    def test_mock_catalog_is_rejected_before_judgment(self):
        executor = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS,
            transport=lambda *_: (200, {}, {"is_mock": True, "items": [DETAIL]}))
        with self.assertRaisesRegex(ValueError, "real festival search"):
            run_api_scenario(executor, lambda *_: self.fail("must not judge"),
                             as_of=date(2026, 11, 26))

    def test_no_api_candidate_does_not_prompt_for_model_key(self):
        with patch("agents.check_reflection_api_live.ToolExecutor"), \
             patch("agents.check_reflection_api_live.run_api_scenario",
                   side_effect=ValueError("no ongoing Seoul festival")), \
             patch("agents.check_reflection_api_live.getpass",
                   side_effect=AssertionError("key prompt must be deferred")), \
             patch("sys.argv", ["check_reflection_api_live", "--base-url",
                                "http://example.test/api/v1"]):
            with self.assertRaisesRegex(ValueError, "no ongoing Seoul festival"):
                main()


if __name__ == "__main__":
    unittest.main()
