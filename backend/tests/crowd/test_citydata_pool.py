import asyncio
from unittest.mock import Mock

import httpx2
import pytest

from api.services import seoul_crowd
from api.providers.seoul_citydata import CityDataError
from tests.crowd.test_seoul_crowd import _service, _reading_for


def test_shared_pool_recovery_and_close(monkeypatch):
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "offline")
    calls = []

    async def handler(request):
        code = request.url.path.split("/")[-1]
        calls.append(code)
        if code == "503":
            return httpx2.Response(503)
        if code == "timeout":
            raise httpx2.ReadTimeout("mock")
        if code == "cancel":
            await asyncio.sleep(10)
        return httpx2.Response(200, json=_reading_for(code))

    service = _service(handler)
    monkeypatch.setattr(seoul_crowd, "get_service", lambda: service)
    quota = Mock()
    quota.try_acquire.return_value = True
    service._quota = quota
    provider = service._provider

    async def run():
        async with seoul_crowd.citydata_lifespan():
            pool = provider._clients[asyncio.get_running_loop()]
            assert not calls
            await asyncio.gather(*(service._reading("POI001") for _ in range(12)))
            await service._reading("POI001")
            assert calls == ["POI001"]
            for code in ("503", "timeout"):
                with pytest.raises(CityDataError):
                    await provider.fetch(code, quota)
                await provider.fetch("POI002", quota)
            task = asyncio.create_task(provider.fetch("cancel", quota))
            while "cancel" not in calls:
                await asyncio.sleep(.001)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await provider.fetch("POI003", quota)
            assert not pool.is_closed and len(calls) == quota.try_acquire.call_count == 7
        assert pool.is_closed and not provider._clients
    asyncio.run(asyncio.wait_for(run(), 5))
