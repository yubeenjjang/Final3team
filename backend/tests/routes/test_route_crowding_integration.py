"""Less-crowded ordering on the three synthetic TMAP alternatives."""

import json
import asyncio
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from api.providers.tmap import _candidate
from api.services.route_crowding import _walk_area, apply_comparison, enrich_route_response
from api.services.seoul_areas import SeoulArea

FIXTURE = Path(__file__).parent / "fixtures" / "tmap_seoul_multi.json"
TIME = "2026-12-08T19:00:00+09:00"


def _signal(level):
    return {"status": "available", "match_status": "unique", "level": level,
            "observed_at": TIME, "source": "synthetic_test", "is_mock": True}


class LessCrowdedRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.candidates = [_candidate(i, row)[0] for i, row in
                          enumerate(fixture["metaData"]["plan"]["itineraries"], 1)]

    def _body(self, preference="less_crowded"):
        return {"route_status": "ready", "route_preference": preference,
                "route_candidates": self.candidates, "notices": [], "score_version": None,
                "coverage": {"region_code": "SEOUL"}}

    def test_reorders_only_supported_candidates_and_keeps_unknown_candidate(self):
        observations = {
            ("c1", 0, "population"): _signal("붐빔"),
            ("c1", 1, "road_traffic"): _signal("정체"),
            ("c1", 1, "bus_onboard"): _signal("혼잡"),
            ("c1", 2, "population"): _signal("붐빔"),
            ("c2", 0, "population"): _signal("여유"),
            ("c2", 2, "population"): _signal("여유"),
        }
        result = apply_comparison(self._body(), observations)
        self.assertEqual([row["candidate_id"] for row in result["route_candidates"]], ["c2", "c1", "c3"])
        self.assertEqual(result["crowd_comparison_status"], "compared")
        self.assertIsNone(result["route_candidates"][2]["crowd_evidence"]["score"])

    def test_insufficient_data_preserves_fastest_order(self):
        result = apply_comparison(self._body(), {})
        self.assertEqual([row["candidate_id"] for row in result["route_candidates"]], ["c1", "c2", "c3"])
        self.assertEqual(result["crowd_comparison_status"], "insufficient")
        self.assertIsNone(result["score_version"])

    def test_other_preference_is_unchanged(self):
        body = self._body("accessible")
        self.assertIs(apply_comparison(body, {}), body)

    def test_walk_must_stay_inside_one_official_area(self):
        area = SeoulArea("test", "test", [[[(37.56, 126.97), (37.56, 126.99),
                                            (37.58, 126.99), (37.58, 126.97), (37.56, 126.97)]]])
        self.assertEqual(_walk_area({"path": [[37.57, 126.98], [37.571, 126.981]]}, (area,)), area)
        self.assertIsNone(_walk_area({"path": [[37.57, 126.98], [37.59, 126.981]]}, (area,)))

    def test_crowd_provider_failure_keeps_base_route_ready(self):
        with patch("api.services.route_crowding._observations", new=AsyncMock(side_effect=TimeoutError)):
            result = asyncio.run(enrich_route_response(self._body()))
        self.assertEqual(result["route_status"], "ready")
        self.assertEqual([row["candidate_id"] for row in result["route_candidates"]], ["c1", "c2", "c3"])
        self.assertEqual(result["crowd_comparison_status"], "insufficient")

    def test_outside_seoul_does_not_fetch_crowd(self):
        body = self._body()
        body["coverage"]["region_code"] = "BUSAN"
        with patch("api.services.route_crowding._observations", new=AsyncMock()) as fetch:
            result = asyncio.run(enrich_route_response(body))
        fetch.assert_not_awaited()
        self.assertEqual(result["route_status"], "ready")
        self.assertEqual(result["crowd_comparison_status"], "insufficient")


if __name__ == "__main__":
    unittest.main()
