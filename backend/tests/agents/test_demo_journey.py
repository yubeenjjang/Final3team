"""Representative demo flow uses the same public festival ID throughout."""

import json
import unittest
from urllib.parse import urlparse

from agents.check_demo_journey import run_demo_journey


class DemoJourneyTests(unittest.TestCase):
    def test_search_detail_route_share_id_and_hide_route_body(self):
        paths = []

        def transport(request, _timeout):
            path = urlparse(request.full_url).path
            paths.append(path)
            if path.endswith("/festivals"):
                return 200, {}, {"is_mock": False, "items": [self.festival()], "total": 1}
            if path.endswith("/festivals/F01"):
                return 200, {}, self.festival()
            if path.endswith("/routes/return"):
                return 200, {}, {"is_mock": False, "route_request_id": "RR01",
                                 "route_status": "ready", "completed_valid_route": True,
                                 "provider": "tmap", "queried_at": "2026-12-01T09:00:00+09:00",
                                 "route_access_token": "private-token",
                                 "route_candidates": [{"path": "private-route-body"}]}
            raise AssertionError(path)

        report = run_demo_journey("https://example.test/api/v1", "F01", "시험 축제", "서울역",
                                  transport=transport, route_wait=lambda _: None)
        self.assertTrue(report["passed"])
        self.assertEqual(report["search"]["matched_id"], "F01")
        self.assertEqual(report["detail"]["matched_id"], "F01")
        self.assertEqual(report["search"]["event_status"], "upcoming")
        self.assertEqual(report["detail"]["start_date"], "2026-12-11")
        self.assertEqual(report["festival_id"], "F01")
        self.assertEqual(len(paths), 3)
        encoded = json.dumps(report, ensure_ascii=False)
        for private in ("private-token", "private-route-body", "서울역"):
            self.assertNotIn(private, encoded)

    def test_search_rejects_different_festival_id_before_route(self):
        paths = []

        def transport(request, _timeout):
            paths.append(urlparse(request.full_url).path)
            return 200, {}, {"is_mock": False, "items": [self.festival("F02")], "total": 1}

        with self.assertRaisesRegex(RuntimeError, "selected real DB ID"):
            run_demo_journey("https://example.test/api/v1", "F01", "시험 축제", "서울역",
                             transport=transport)
        self.assertEqual(len(paths), 1)

    @staticmethod
    def festival(festival_id="F01"):
        return {"is_mock": False, "festival_id": festival_id, "name": "시험 축제",
                "region_code": "SEOUL", "venue_name": "시험 광장", "source": "tourapi",
                "event_status": "upcoming", "start_date": "2026-12-11", "end_date": "2026-12-31",
                "last_synced_at": "2026-12-01T09:00:00+09:00"}


if __name__ == "__main__":
    unittest.main()
