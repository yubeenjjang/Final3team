"""Station access matching uses official name, line and location together."""

import asyncio
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import api.services as services

from api.services.metro_station_access import (
    access_points_for_candidate, load_stations, match_station,
)
from api.services.route_crowding import _metro_access_evidence


class MetroStationAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seoul_line1 = next(row for row in load_stations() if row["station_id"] == "0150")

    def test_seoul_station_line_one_does_not_match_airport_rail(self):
        station = self.seoul_line1
        result = match_station({"name": "서울역", "lat": station["lat"], "lng": station["lng"]}, "1호선")
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["station_id"], "0150")

    def test_noryangjin_service_line_matches_the_gyeongbu_master_record(self):
        station = next(row for row in load_stations() if row["station_id"] == "1004")
        stop = {"name": "노량진", "lat": station["lat"], "lng": station["lng"]}
        line_one = match_station(stop, "1호선")
        self.assertEqual((line_one["station_id"], line_one["line"]), ("1004", "경부선"))
        self.assertEqual(match_station(stop, "9호선")["station_id"], "4117")
        self.assertEqual(match_station(stop, "2호선")["status"], "unknown")
        self.assertEqual(match_station({**stop, "lat": station["lat"] + 0.02}, "1호선")["status"], "unknown")

    def test_transfer_station_without_line_is_ambiguous(self):
        station = self.seoul_line1
        result = match_station({"name": "서울역", "lat": station["lat"], "lng": station["lng"]}, None)
        self.assertEqual(result["status"], "ambiguous")

    def test_wrong_location_and_missing_coordinates_are_not_guessed(self):
        station = self.seoul_line1
        self.assertEqual(match_station({"name": "서울역", "lat": station["lat"] + 0.02,
                                        "lng": station["lng"]}, "1호선")["status"], "unknown")
        self.assertEqual(match_station({"name": "서울역"}, "1호선")["status"], "unknown")

    def test_boarding_and_alighting_are_separate_access_points(self):
        station = self.seoul_line1
        candidate = {"legs": [{"mode": "subway", "line": "1호선",
                               "stops": [{"name": "서울역", "lat": station["lat"], "lng": station["lng"]},
                                         {"name": "서울역", "lat": station["lat"], "lng": station["lng"]}]}]}
        points = access_points_for_candidate(candidate)
        self.assertEqual([point["role"] for point in points], ["board", "alight"])
        self.assertTrue(all(point["station_id"] == "0150" for point in points))

    def test_station_area_is_displayed_without_double_counting_walk(self):
        station = self.seoul_line1
        candidate = {"candidate_id": "c1", "legs": [{"mode": "subway", "line": "1호선",
                         "stops": [{"name": "서울역", "lat": station["lat"], "lng": station["lng"]},
                                   {"name": "서울역", "lat": station["lat"], "lng": station["lng"]}]}]}
        class FakeService:
            async def get_area(self, area, distance=0.0):
                return SimpleNamespace(status="ok", data=SimpleNamespace(
                    congest_level="보통", observed_at=datetime(2026, 11, 30, tzinfo=timezone(timedelta(hours=9)))))

        fake_crowd = SimpleNamespace(uses_real_crowd=lambda: True, get_service=lambda: FakeService())
        observations = {("c1", 0, "population"): {"status": "available", "target_id": "POI033"}}
        with patch.object(services, "seoul_crowd", fake_crowd, create=True):
            evidence = asyncio.run(_metro_access_evidence([candidate], observations))
        self.assertEqual(len(evidence["c1"]), 2)
        self.assertTrue(all(point["already_counted_in_walk"] for point in evidence["c1"]))
        self.assertTrue(all(not point["included_in_score"] for point in evidence["c1"]))
        self.assertTrue(all(point["surrounding_population"]["level"] == "보통" for point in evidence["c1"]))


if __name__ == "__main__":
    unittest.main()
