"""Compare three synthetic TMAP candidates with controlled crowd observations."""

import json
import unittest
from pathlib import Path

from api.providers.tmap import _candidate
from api.services.route_crowding_score import evaluate_candidates

FIXTURE = Path(__file__).parent / "fixtures" / "tmap_seoul_multi.json"
TIME = "2026-12-08T19:00:00+09:00"


def observation(level: str, source: str = "test") -> dict[str, str]:
    return {"status": "available", "match_status": "unique", "level": level,
            "observed_at": TIME, "source": source, "is_mock": True}


class RouteCrowdingScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.candidates = [_candidate(index, row)[0] for index, row in
                          enumerate(raw["metaData"]["plan"]["itineraries"], start=1)]

    def test_subway_wins_when_fast_bus_crosses_crowded_observed_segments(self):
        observations = {
            ("c1", 0, "population"): observation("붐빔"),
            ("c1", 1, "road_traffic"): observation("정체"),
            ("c1", 1, "bus_onboard"): observation("혼잡"),
            ("c1", 2, "population"): observation("붐빔"),
            ("c2", 0, "population"): observation("여유"),
            ("c2", 2, "population"): observation("여유"),
            ("c3", 0, "population"): observation("보통"),
            ("c3", 1, "road_traffic"): observation("서행"),
            ("c3", 2, "population"): observation("보통"),
            ("c3", 4, "population"): observation("보통"),
        }
        # Candidate C's bus stop match is ambiguous; its road signal cannot be used.
        observations[("c3", 1, "road_traffic")]["match_status"] = "ambiguous"
        scored = evaluate_candidates(self.candidates, observations)
        self.assertEqual([row["candidate_id"] for row in scored], ["c1", "c2", "c3"])
        self.assertGreater(scored[1]["crowd_evidence"]["score"], scored[0]["crowd_evidence"]["score"])
        self.assertTrue(scored[1]["crowd_evidence"]["is_mock"])
        self.assertEqual(scored[2]["crowd_evidence"]["status"], "insufficient")
        self.assertIsNone(scored[2]["crowd_evidence"]["score"])

    def test_missing_and_stale_signals_do_not_look_uncrowded(self):
        observations = {("c1", 0, "population"): observation("여유")}
        observations[("c1", 1, "road_traffic")] = {**observation("원활"), "status": "stale"}
        scored = evaluate_candidates(self.candidates[:1], observations)[0]["crowd_evidence"]
        self.assertEqual(scored["status"], "insufficient")
        self.assertIsNone(scored["score"])
        self.assertLess(scored["coverage"], 0.6)


if __name__ == "__main__":
    unittest.main()
