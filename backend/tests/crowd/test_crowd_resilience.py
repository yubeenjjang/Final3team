"""Crowd failures and stale data must preserve map and route availability."""

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from api.providers.seoul_citydata import PopulationReading
from api.services import crowd_map
from api.services.seoul_areas import SeoulArea
from api.services.seoul_crowd import SeoulCrowdService

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone(timedelta(hours=9)))
AREA = SeoulArea("TEST", "시험 구역", [[[(37.56, 126.97), (37.56, 126.99),
                                          (37.58, 126.99), (37.58, 126.97), (37.56, 126.97)]]])


class CrowdResilienceTests(unittest.TestCase):
    def test_unexpected_provider_failure_becomes_unavailable(self):
        class BrokenProvider:
            async def fetch(self, area_code, quota):
                raise RuntimeError("provider failed")

        result = asyncio.run(SeoulCrowdService(BrokenProvider(), now=lambda: NOW).get_area(AREA))
        self.assertEqual(result.status, "unavailable")
        self.assertIsNone(result.data)
        self.assertEqual(result.error.code, "SOURCE_RESULT_ERROR")

    def test_old_observation_is_marked_stale(self):
        class OldProvider:
            async def fetch(self, area_code, quota):
                return PopulationReading("보통", "yellow", "시험", 100, 200,
                                         NOW - timedelta(minutes=46), False)

        result = asyncio.run(SeoulCrowdService(OldProvider(), now=lambda: NOW).get_area(AREA))
        self.assertEqual(result.status, "stale")
        self.assertEqual(result.data.observed_at, NOW - timedelta(minutes=46))

    def test_non_seoul_map_returns_unsupported_without_fetch(self):
        festival = SimpleNamespace(region_code="BUSAN", lat=35.1, lng=129.0)
        with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
             patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock()) as facilities:
            result = asyncio.run(crowd_map.get_crowd_map("fst_000001"))
        self.assertFalse(result["coverage"]["supported"])
        self.assertTrue(all(layer["status"] == "unsupported" for layer in result["layers"].values()))
        facilities.assert_not_awaited()

    def test_map_keeps_population_result_when_facilities_fail(self):
        festival = SimpleNamespace(region_code="SEOUL", lat=37.57, lng=126.98)
        reading = SimpleNamespace(status="unavailable", data=None)
        fake_service = SimpleNamespace(get_area=AsyncMock(return_value=reading))
        with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
             patch.object(crowd_map.seoul_crowd, "uses_real_crowd", return_value=True), \
             patch.object(crowd_map.seoul_crowd, "get_service", return_value=fake_service), \
             patch.object(crowd_map, "approved_area_codes", return_value={"TEST"}), \
             patch.object(crowd_map, "needs_human_review", return_value=True), \
             patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA,), source_url="test")), \
             patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock(side_effect=RuntimeError)):
            result = asyncio.run(crowd_map.get_crowd_map("fst_000001"))
        self.assertEqual(result["layers"]["population"]["status"], "unavailable")
        self.assertEqual(len(result["layers"]["population"]["features"]), 1)
        self.assertEqual(result["layers"]["metro_access"]["status"], "unavailable")

    def test_map_marks_old_population_reading_stale(self):
        festival = SimpleNamespace(region_code="SEOUL", lat=37.57, lng=126.98)
        area_data = SimpleNamespace(observed_at=NOW - timedelta(minutes=46), congest_level="보통",
                                    population_min=100, population_max=200)
        fake_service = SimpleNamespace(get_area=AsyncMock(return_value=SimpleNamespace(status="stale", data=area_data)))
        with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
             patch.object(crowd_map.seoul_crowd, "uses_real_crowd", return_value=True), \
             patch.object(crowd_map.seoul_crowd, "get_service", return_value=fake_service), \
             patch.object(crowd_map, "approved_area_codes", return_value={"TEST"}), \
             patch.object(crowd_map, "needs_human_review", return_value=True), \
             patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA,), source_url="test")), \
             patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock(side_effect=RuntimeError)):
            result = asyncio.run(crowd_map.get_crowd_map("fst_000001"))
        self.assertEqual(result["layers"]["population"]["status"], "stale")
        self.assertEqual(result["layers"]["population"]["features"][0]["properties"]["status"], "stale")


if __name__ == "__main__":
    unittest.main()
