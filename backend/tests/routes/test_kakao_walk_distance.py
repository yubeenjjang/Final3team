"""Reported walking distances are compared without inventing missing sections."""
import asyncio
import unittest

from api.providers.kakao import _candidate
from api.services.route_comparison import attach_recommendations


def candidate(index, distances):
    return _candidate(index, {
        "properties": {"totalTime": 1200, "totalDistance": 5000, "transfers": 1,
                       "fare": {"value": 1500}},
        "steps": [{"properties": {"type": "WALKING", "time": 60, "distance": distance}}
                  for distance in distances],
    })


class KakaoWalkDistanceTests(unittest.TestCase):
    def test_sums_reported_sections(self):
        self.assertEqual(candidate(1, [100, 225])["walk_m"], 325)

    def test_missing_sections_stay_unknown(self):
        self.assertIsNone(candidate(1, [])["walk_m"])
        self.assertIsNone(candidate(1, [100, None])["walk_m"])

    def test_invalid_distances_stay_unknown(self):
        for distance in [-1, float("nan"), float("inf"), True, "100"]:
            self.assertIsNone(candidate(1, [distance])["walk_m"])

    def test_min_walk_selects_shortest_known_candidate(self):
        body = {"route_status": "ready", "provider": "kakao", "is_mock": True,
                "route_candidates": [candidate(1, []), candidate(2, [225]), candidate(3, [126])]}
        result = asyncio.run(attach_recommendations(body))["route_recommendations"]["min_walk"]
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["candidate_id"], "c3")
        self.assertIn("첫·끝 도보", result["reason"])


if __name__ == "__main__":
    unittest.main()
