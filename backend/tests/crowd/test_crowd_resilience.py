"""Crowd failures and stale data must preserve map and route availability."""

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from api.providers.seoul_citydata import CityDataError, PopulationReading
from api.services import crowd_map
from api.services.seoul_areas import SeoulArea
from api.services.seoul_crowd import SeoulCrowdService

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone(timedelta(hours=9)))
AREA = SeoulArea("TEST", "시험 구역", [[[(37.56, 126.97), (37.56, 126.99),
                                          (37.58, 126.99), (37.58, 126.97), (37.56, 126.97)]]])


class CrowdResilienceTests(unittest.TestCase):
    def test_failure_backoff_grows_to_twenty_minutes_and_resets_at_kst_midnight(self):
        clock = [0.0]
        current = [NOW.replace(hour=23, minute=59)]
        calls = []

        class FailingProvider:
            async def fetch(self, area_code, quota):
                calls.append(area_code)
                raise CityDataError("temporary", retryable=True)

        service = SeoulCrowdService(FailingProvider(), now=lambda: current[0], clock=lambda: clock[0])

        async def check():
            first = await service.get_area(AREA)
            self.assertEqual(first.status, "unavailable")
            self.assertEqual(len(calls), 1)

            delayed = await service.get_area(AREA)
            self.assertEqual(delayed.error.code, "SOURCE_RETRY_DELAYED")
            self.assertEqual(len(calls), 1)

            # 첫 실패 뒤 5분, 두 번째 실패 뒤 10분, 이후에는 20분으로 제한한다.
            for retry_at, expected_calls in ((300, 2), (900, 3), (2100, 4)):
                clock[0] = retry_at - 0.1
                delayed = await service.get_area(AREA)
                self.assertEqual(delayed.error.code, "SOURCE_RETRY_DELAYED")
                self.assertEqual(len(calls), expected_calls - 1)
                clock[0] = retry_at
                result = await service.get_area(AREA)
                self.assertEqual(result.status, "unavailable")
                self.assertEqual(len(calls), expected_calls)

            clock[0] = 3299.9
            delayed = await service.get_area(AREA)
            self.assertEqual(delayed.error.code, "SOURCE_RETRY_DELAYED")
            self.assertEqual(len(calls), 4)
            clock[0] = 3300
            result = await service.get_area(AREA)
            self.assertEqual(result.status, "unavailable")
            self.assertEqual(len(calls), 5)

            # KST 자정에는 일일 쿼터와 함께 실패 횟수·대기 시간도 초기화한다.
            current[0] += timedelta(minutes=1)
            clock[0] = 3301
            await service.get_area(AREA)
            self.assertEqual(len(calls), 6)

        asyncio.run(check())

    def test_failure_cooldown_and_recovery_without_restart(self):
        clock = [0.0]
        current = [NOW]
        failing = [False]
        calls = []

        class Provider:
            async def fetch(self, area_code, quota):
                calls.append(area_code)
                if failing[0]:
                    raise CityDataError("temporary", retryable=True)
                return PopulationReading("여유", "green", "시험", 100, 200, current[0], False)

        service = SeoulCrowdService(Provider(), now=lambda: current[0], clock=lambda: clock[0])

        async def check():
            self.assertFalse((await service.get_area(AREA)).last_success_used)
            failing[0] = True
            clock[0] = 61
            current[0] += timedelta(minutes=2)
            fallback = await service.get_area(AREA)
            self.assertTrue(fallback.last_success_used)
            self.assertTrue(fallback.latest_fetch_failed)
            self.assertEqual(fallback.data.observed_at, NOW)
            await service.get_area(AREA)
            self.assertEqual(len(calls), 2)
            current[0] = NOW + timedelta(minutes=46)
            self.assertEqual((await service.get_area(AREA)).status, "unavailable")
            self.assertEqual(len(calls), 2)
            failing[0] = False
            clock[0] = 362
            recovered = await service.get_area(AREA)
            self.assertEqual(recovered.status, "ok")
            self.assertFalse(recovered.last_success_used)
            self.assertEqual(recovered.data.observed_at, current[0])
            self.assertEqual(len(calls), 3)
            self.assertNotIn(AREA.code, service._failures)

        asyncio.run(check())

    def test_disabled_map_layers_never_call_sources(self):
        festival = SimpleNamespace(region_code="SEOUL", lat=37.57, lng=126.98)
        population = AsyncMock()
        roads = AsyncMock()
        with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
             patch.object(crowd_map, "approved_area_codes", return_value={"TEST"}), \
             patch.object(crowd_map, "needs_human_review", return_value=True), \
             patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA,), source_url="test")), \
             patch.object(crowd_map.seoul_crowd, "get_service", return_value=SimpleNamespace(get_area=population)), \
             patch.object(crowd_map.seoul_road_traffic, "get_service", return_value=SimpleNamespace(get_area=roads)), \
             patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock()) as facilities:
            result = asyncio.run(crowd_map.get_crowd_map("fst_000001", include_population=False,
                                                         include_roads=False, include_metro_access=False))
        population.assert_not_awaited()
        roads.assert_not_awaited()
        facilities.assert_not_awaited()
        self.assertEqual(result["layers"]["population"]["reason"], "layer_disabled")

    def test_road_only_map_skips_population_and_returns_roads(self):
        festival = SimpleNamespace(region_code="SEOUL", lat=37.57, lng=126.98)
        road = {"properties": {"link_id": "fixture-road", "observed_at": NOW.isoformat()}}
        roads = AsyncMock(return_value={"status": "ok", "features": [road]})
        with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
             patch.object(crowd_map, "approved_area_codes", return_value={AREA.code}), \
             patch.object(crowd_map, "needs_human_review", return_value=True), \
             patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA,), source_url="test")), \
             patch.object(crowd_map.seoul_crowd, "get_service") as population, \
             patch.object(crowd_map.seoul_road_traffic, "uses_real_roads", return_value=True), \
             patch.object(crowd_map.seoul_road_traffic, "get_service", return_value=SimpleNamespace(get_area=roads)):
            result = asyncio.run(crowd_map.get_crowd_map(
                "fst_000001", include_population=False, include_roads=True, include_metro_access=False,
            ))
        population.assert_not_called()
        roads.assert_awaited_once_with(AREA.code)
        self.assertEqual(result["layers"]["population"]["reason"], "layer_disabled")
        self.assertEqual(result["layers"]["road_traffic"]["status"], "ok")
        self.assertEqual(result["layers"]["road_traffic"]["features"], [road])

    def test_recent_success_survives_temporary_source_failure_only_within_45_minutes(self):
        clock = [0.0]
        current = [NOW]

        class FickleProvider:
            calls = 0

            async def fetch(self, area_code, quota):
                self.calls += 1
                if self.calls > 1:
                    raise CityDataError("서울시 일시 오류", retryable=True)
                return PopulationReading("여유", "green", "시험", 100, 200, NOW, False)

        provider = FickleProvider()
        service = SeoulCrowdService(provider, now=lambda: current[0], clock=lambda: clock[0])

        async def check():
            first = await service.get_area(AREA)
            self.assertEqual(first.status, "ok")
            clock[0] = 61
            current[0] = NOW + timedelta(minutes=10)
            fallback = await service.get_area(AREA)
            self.assertEqual(fallback.status, "ok")
            self.assertEqual(fallback.data.observed_at, NOW)
            current[0] = NOW + timedelta(minutes=46)
            unavailable = await service.get_area(AREA)
            self.assertEqual(unavailable.status, "unavailable")
            self.assertIsNone(unavailable.data)
            self.assertEqual(provider.calls, 2)  # 실패 뒤 재조회 대기 중에는 원본을 다시 호출하지 않는다.

        asyncio.run(check())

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
