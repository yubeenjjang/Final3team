"""Bounded road observations, independent of the population layer."""

import asyncio
import os
from datetime import datetime, timedelta
from functools import lru_cache
from time import monotonic

from api.providers.quota import QuotaGuard
from api.providers.route_base import KST
from api.providers.seoul_road_traffic import RoadReading, SeoulRoadTraffic
from .api_call_status import record_result

_CACHE_SECONDS = 60
_STALE_AFTER = timedelta(minutes=15)


def uses_real_roads() -> bool:
    return os.environ.get("ROAD_TRAFFIC_PROVIDER", "mock") == "real"


class SeoulRoadService:
    def __init__(self, provider: SeoulRoadTraffic | None = None) -> None:
        self._provider = provider or SeoulRoadTraffic()
        self._quota: QuotaGuard | None = None
        self._cache: dict[str, tuple[float, RoadReading]] = {}
        self._inflight: dict[str, asyncio.Task[RoadReading]] = {}
        self._failures: dict[str, tuple[int, float]] = {}

    async def get_area(self, area_code: str) -> dict[str, object]:
        try:
            reading, fallback = await self._reading(area_code)
            age = datetime.now(KST) - reading.observed_at
            if age < timedelta(0):
                raise ValueError("future road observation")
            status = "stale" if age > _STALE_AFTER else "ok"
            return {
                "status": status,
                "last_success_used": fallback,
                "latest_fetch_failed": fallback,
                "observed_at": reading.observed_at.isoformat(),
                "features": [{
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": link.coordinates},
                    "properties": {
                        "area_code": area_code, "link_id": link.link_id, "road_name": link.name,
                        "congest_level": link.level, "speed_kmh": link.speed_kmh,
                        "observed_at": reading.observed_at.isoformat(),
                        "time_scope": "road_section", "source": "seoul_citydata",
                        "status": status,
                        "last_success_used": fallback,
                        "latest_fetch_failed": fallback,
                    },
                } for link in reading.links],
            }
        except Exception:
            return {"status": "unavailable", "observed_at": None, "features": []}

    async def _reading(self, area_code: str) -> tuple[RoadReading, bool]:
        cached = self._cache.get(area_code)
        if cached and monotonic() < cached[0]:
            return cached[1], False
        cooldown = self._failures.get(area_code)
        if cooldown and monotonic() < cooldown[1]:
            if cached and timedelta(0) <= datetime.now(KST) - cached[1].observed_at <= _STALE_AFTER:
                return cached[1], True
            raise ValueError("road source retry delayed")
        task = self._inflight.get(area_code)
        if task is None:
            if self._quota is None:
                self._quota = QuotaGuard(crowd=True)
            task = asyncio.create_task(self._fetch(area_code))
            self._inflight[area_code] = task
            task.add_done_callback(lambda _: self._inflight.pop(area_code, None))
        try:
            reading = await asyncio.shield(task)
        except Exception:
            if cached:
                age = datetime.now(KST) - cached[1].observed_at
                if timedelta(0) <= age <= _STALE_AFTER:
                    return cached[1], True
            raise
        self._cache[area_code] = (monotonic() + _CACHE_SECONDS, reading)
        self._failures.pop(area_code, None)
        return reading, False

    async def _fetch(self, area_code: str) -> RoadReading:
        try:
            reading = await self._provider.fetch(area_code, self._quota)
            age = datetime.now(KST) - reading.observed_at
            await record_result("seoul_road", "success" if timedelta(0) <= age <= _STALE_AFTER else "failed")
            return reading
        except Exception:
            failures = self._failures.get(area_code, (0, 0))[0] + 1
            self._failures[area_code] = (failures, monotonic() + min(300 * (2 ** (failures - 1)), 1200))
            cached = self._cache.get(area_code)
            fallback = cached is not None and timedelta(0) <= datetime.now(KST) - cached[1].observed_at <= _STALE_AFTER
            await record_result("seoul_road", "partial" if fallback else "failed")
            raise


@lru_cache(maxsize=1)
def get_service() -> SeoulRoadService:
    return SeoulRoadService()
