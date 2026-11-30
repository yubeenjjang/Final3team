"""Check that route live evidence contains metadata only."""

import unittest

from agents.check_route_live import run_route_check
from agents.tools import ROUTE_TOOLS, ToolExecutor


class RouteLiveTests(unittest.TestCase):
    def test_queued_to_ready_keeps_token_and_body_private(self):
        requests = []

        def transport(request, _timeout):
            requests.append(request)
            if request.get_method() == "POST":
                return 202, {}, {
                    "route_request_id": "RR01", "route_status": "queued",
                    "route_access_token": "private-token", "retry_after_s": 2,
                    "completed_valid_route": False, "is_mock": False,
                }
            self.assertEqual(request.get_header("X-route-access-token"), "private-token")
            return 200, {}, {
                "route_request_id": "RR01", "route_status": "ready",
                "completed_valid_route": True, "provider": "tmap",
                "queried_at": "2026-11-30T12:00:00+09:00", "is_mock": False,
                "route_candidates": [{"path": "private-route-body"}],
            }

        executor = ToolExecutor("https://example.test/api/v1", ROUTE_TOOLS,
                                transport=transport)
        result = run_route_check(executor, "F01", "서울역", wait=lambda _: None)
        self.assertEqual(result["outcome"], "answered")
        self.assertEqual(result["provider"], "tmap")
        self.assertEqual(result["queried_at"], "2026-11-30T12:00:00+09:00")
        self.assertEqual(len(requests), 2)
        self.assertFalse(result["is_mock"])
        self.assertTrue(result["real_verified"])
        self.assertNotIn("private-token", str(result))
        self.assertNotIn("private-route-body", str(result))

    def test_no_route_records_failure_without_body(self):
        def transport(_request, _timeout):
            return 200, {}, {
                "route_request_id": "RR02", "route_status": "unavailable",
                "completed_valid_route": False, "is_mock": False,
                "error": {"code": "ROUTE_NO_RESULT", "message": "private-supplier-detail"},
                "route_candidates": [{"path": "private-route-body"}],
            }

        executor = ToolExecutor("https://example.test/api/v1", ROUTE_TOOLS,
                                transport=transport)
        result = run_route_check(executor, "F01", "서울역", wait=lambda _: None)
        self.assertEqual(result["outcome"], "unavailable")
        self.assertEqual(result["error_code"], "ROUTE_NO_RESULT")
        self.assertEqual(len(result["calls"]), 1)
        self.assertNotIn("private-supplier-detail", str(result))
        self.assertNotIn("private-route-body", str(result))

    def test_processing_stops_after_bounded_polls(self):
        calls = []

        def transport(request, _timeout):
            calls.append(request)
            return (202 if request.get_method() == "POST" else 200), {}, {
                "route_request_id": "RR03", "route_status": "processing",
                "route_access_token": "private-token", "retry_after_s": 1,
                "completed_valid_route": False, "is_mock": False,
            }

        executor = ToolExecutor("https://example.test/api/v1", ROUTE_TOOLS,
                                transport=transport)
        result = run_route_check(executor, "F01", "서울역", max_polls=2,
                                 wait=lambda _: None)
        self.assertEqual(result["outcome"], "pending")
        self.assertEqual(len(calls), 3)
        self.assertNotIn("private-token", str(result))


if __name__ == "__main__":
    unittest.main()
