"""Opt-in cancellation does not leave orphan supplier work or harm shared v1 readers."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.providers.seoul_citydata import PopulationReading
from api.services.seoul_crowd import SeoulCrowdService


def _reading():
    return PopulationReading("보통", "#000000", "test", 1, 2,
                             datetime.now(timezone(timedelta(hours=9))), False)


def test_v2_orphaned_lookup_is_cancelled():
    async def scenario():
        started = asyncio.Event()
        cancelled = asyncio.Event()
        async def fetch(*_):
            started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.set()
                raise
        service = SeoulCrowdService(SimpleNamespace(fetch=fetch))
        service.__dict__["_quota"] = object()
        waiter = asyncio.create_task(service._reading("A", cancel_orphaned_on_cancel=True))
        await started.wait()
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        await asyncio.wait_for(cancelled.wait(), 1)
        await asyncio.sleep(0)
        assert "A" not in service._inflight
        assert service._waiters == {}
    asyncio.run(scenario())


def test_v2_cancel_does_not_cancel_another_reader():
    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        cancelled = False
        async def fetch(*_):
            nonlocal cancelled
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled = True
                raise
            return _reading()
        service = SeoulCrowdService(SimpleNamespace(fetch=fetch))
        service.__dict__["_quota"] = object()
        first = asyncio.create_task(service._reading("A", cancel_orphaned_on_cancel=True))
        await started.wait()
        second = asyncio.create_task(service._reading("A"))
        while service._waiters.get("A") != 2:
            await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        result, _ = await asyncio.wait_for(second, 1)
        assert isinstance(result, PopulationReading)
        assert not cancelled
        assert service._waiters == {}
    asyncio.run(scenario())
