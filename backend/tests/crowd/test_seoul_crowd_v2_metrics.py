"""Separate service lookups, cache hits, and mock-transport HTTP attempts."""

import asyncio
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace

import httpx2

from api.providers.seoul_citydata import PopulationReading, SeoulCityData
from api.services.seoul_areas import load_catalog
from api.services.seoul_crowd import SeoulCrowdService


AREA = load_catalog().areas[0]


def test_cached_reading_counts_cache_hit_without_external_request():
    now = datetime.now(timezone(timedelta(hours=9)))
    service = SeoulCrowdService(SeoulCityData())
    reading = PopulationReading("보통", "yellow", "test", 1, 2, now, False)
    service._cache[AREA.code] = (monotonic() + 60, reading)
    metrics = {"external_api_call_count": 0, "cache_hit_count": 0}
    result = asyncio.run(service.get_area(AREA, metrics=metrics))
    assert result.status == "ok"
    assert metrics["cache_hit_count"] == 1
    assert metrics["external_api_call_count"] == 0


def test_mock_transport_counts_actual_http_attempt_but_no_live_api(monkeypatch):
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "TEST_KEY_DO_NOT_USE")
    requests = []
    def handle(request):
        requests.append(request)
        return httpx2.Response(503)
    service = SeoulCrowdService(SeoulCityData(transport=httpx2.MockTransport(handle)))
    service.__dict__["_quota"] = SimpleNamespace(try_acquire=lambda _: True)
    metrics = {"external_api_call_count": 0, "cache_hit_count": 0}
    result = asyncio.run(service.get_area(AREA, metrics=metrics))
    assert result.status == "unavailable"
    assert len(requests) == metrics["external_api_call_count"] == 1
    assert metrics["cache_hit_count"] == 0
