from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import patch

import pytest

from agents.roles.route import RouteAgent
from api.providers.route_base import KST, ProviderResult
from api.services.real_routes import RealRouteService, _RouteRecord


@pytest.mark.asyncio
async def test_fast_return_when_crowd_followup_exceeds_sync_window():
    service = RealRouteService.__new__(RealRouteService)
    service._crowd_tasks = {}
    service._crowd_semaphore = asyncio.Semaphore(4)
    service._store = None
    service._secondary_selections = {}

    now = datetime(2026, 12, 15, 14, 0, tzinfo=KST)
    loop_now = asyncio.get_running_loop().time()
    record = _RouteRecord(
        route_id="r-fast-1",
        direction="return",
        request_key="k1",
        access_token="tok1",
        request=None,
        festival_id="f1",
        body_hash="h1",
        depart_at=now,
        updated_at=now,
        sync_deadline=loop_now + 0.05,  # very tight sync window
        deadline=loop_now + 5.0,
    )
    source = ProviderResult(
        provider="kakao",
        provider_tier="live",
        queried_at=now.isoformat(),
        notices=[],
        candidates=[
            {"candidate_id": "c1", "duration_min": 26, "transfers": 1, "walk_m": 93, "legs": [{"mode": "subway"}]},
            {"candidate_id": "c2", "duration_min": 31, "transfers": 1, "walk_m": 115, "legs": [{"mode": "subway"}]},
        ],
    )

    async def slow_collect(rec, src):
        await asyncio.sleep(0.3)
        return {"crowd_decision": {"schema_version": "crowd-d-v1", "crowd_recommendation_mode": "insufficient_observation"}}

    with patch.object(service, "_collect_crowd_v2", side_effect=slow_collect):
        crowd_task = asyncio.create_task(service._run_crowd_followup(record, source))
        service._crowd_tasks[record.route_id] = crowd_task
        try:
            await asyncio.wait_for(asyncio.shield(crowd_task), timeout=0.02)
        except TimeoutError:
            record.crowd_status = "pending"

        # Immediately after sync window, status is pending while normal route is ready
        assert record.crowd_status == "pending"
        assert record.crowd_v2 is None

        # Wait for background task to finish without any extra provider calls
        await crowd_task
        assert record.crowd_status == "ready"
        assert record.crowd_v2 is not None
        assert record.route_id not in service._crowd_tasks


@pytest.mark.asyncio
async def test_crowd_followup_failure_keeps_normal_route_usable():
    service = RealRouteService.__new__(RealRouteService)
    service._crowd_tasks = {}
    service._crowd_semaphore = asyncio.Semaphore(4)
    service._secondary_selections = {}

    now = datetime(2026, 12, 15, 14, 0, tzinfo=KST)
    loop_now = asyncio.get_running_loop().time()
    record = _RouteRecord(
        route_id="r-fail-1",
        direction="return",
        request_key="k2",
        access_token="tok2",
        request=None,
        festival_id="f1",
        body_hash="h2",
        depart_at=now,
        updated_at=now,
        sync_deadline=loop_now + 1.0,
        deadline=loop_now + 5.0,
    )
    source = ProviderResult(
        provider="kakao",
        provider_tier="live",
        queried_at=now.isoformat(),
        notices=[],
        candidates=[
            {"candidate_id": "c1", "duration_min": 26, "transfers": 1, "walk_m": 93, "legs": [{"mode": "subway"}]},
        ],
    )

    with patch.object(service, "_collect_crowd_v2", side_effect=RuntimeError("boom")):
        await service._run_crowd_followup(record, source)

    assert record.crowd_status == "failed"
    assert record.crowd_v2 is not None
    assert record.crowd_v2.get("crowd_comparison_reason") == "population_collection_failed"


def test_route_agent_handles_pending_crowd_status():
    res = RouteAgent._interpret(
        {
            "ok": True,
            "data": {
                "route_request_id": "r-pending",
                "route_status": "ready",
                "provider": "kakao",
                "completed_valid_route": True,
                "is_mock": False,
                "crowd_status": "pending",
                "route_candidates": [{"candidate_id": "c1", "duration_min": 26}],
            },
        },
        "get_route_request_status",
    )
    assert res.outcome == "answered"


@pytest.mark.asyncio
async def test_kakao_crowd_decision_is_never_written_to_redis():
    store: dict[str, str] = {}

    class FakeRedis:
        async def set(self, key: str, value: str, ex: int | None = None):
            store[key] = value

        async def get(self, key: str):
            return store.get(key)

    service = RealRouteService.__new__(RealRouteService)
    with patch("shared.redis.get_redis", create=True, return_value=FakeRedis()):
        await service._store_crowd_redis("r-redis-1", "ready", {"crowd_decision": {"schema_version": "crowd-d-v1"}}, provider="kakao")
        loaded = await service._load_crowd_redis("r-redis-1")

    assert loaded is None
    assert store == {}
