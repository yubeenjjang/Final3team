"""STEP 09-1D-59-6: 3.0s crowd collection budget unit tests."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from api.services import real_routes, route_crowding, route_station_population


def _fake_record(loop_now: float, *, sync_remaining: float, total_remaining: float = 10.0):
    return SimpleNamespace(
        route_id="r-test",
        festival=SimpleNamespace(region_code="SEOUL"),
        sync_deadline=loop_now + sync_remaining,
        deadline=loop_now + total_remaining,
        accepted=False,
    )


def _fake_source(provider: str = "kakao"):
    return SimpleNamespace(
        provider=provider,
        candidates=[
            {"candidate_id": "c1", "duration_min": 26, "transfers": 1, "walk_m": 93},
            {"candidate_id": "c2", "duration_min": 31, "transfers": 1, "walk_m": 115},
        ],
    )


def test_default_collection_timeout_is_3_seconds():
    assert route_station_population.DEFAULT_COLLECTION_TIMEOUT_S == 3.0


@pytest.mark.asyncio
async def test_collect_crowd_v2_uses_3s_default_budget_on_normal_response():
    loop = asyncio.get_running_loop()
    service = real_routes.RealRouteService()
    record = _fake_record(loop.time(), sync_remaining=7.5)
    source = _fake_source("kakao")
    captured: dict[str, float] = {}

    async def fake_collect(candidates, *, provider, timeout_s, **kwargs):
        captured["timeout_s"] = timeout_s
        return {
            "candidates": candidates,
            "crowd_comparison_status": "compared",
            "ranked_comparable_candidate_ids": ["c1", "c2"],
            "evaluations": [],
            "collection_diagnostics": {"status": "ok"},
        }

    with patch.object(route_crowding, "collect_v2_comparison", side_effect=fake_collect):
        summary = await service._collect_crowd_v2(record, source, inline_summary=True)

    assert captured["timeout_s"] == 3.0
    assert summary["crowd_collection_diagnostics"]["crowd_time_budget_ms"] == 3000.0


@pytest.mark.asyncio
async def test_collect_crowd_v2_caps_budget_by_remaining_time():
    loop = asyncio.get_running_loop()
    service = real_routes.RealRouteService()
    record = _fake_record(loop.time(), sync_remaining=1.8)
    source = _fake_source("kakao")
    captured: dict[str, float] = {}

    async def fake_collect(candidates, *, provider, timeout_s, **kwargs):
        captured["timeout_s"] = timeout_s
        return {
            "candidates": candidates,
            "crowd_comparison_status": "uncompared",
            "ranked_comparable_candidate_ids": [],
            "evaluations": [],
            "reason": "insufficient_observation",
            "collection_diagnostics": {"status": "ok"},
        }

    with patch.object(route_crowding, "collect_v2_comparison", side_effect=fake_collect):
        summary = await service._collect_crowd_v2(record, source, inline_summary=True)

    assert 1.4 <= captured["timeout_s"] <= 1.7
    assert summary["crowd_collection_diagnostics"]["crowd_time_budget_ms"] < 2000.0


@pytest.mark.asyncio
async def test_collect_crowd_v2_insufficient_sync_time_skips_collection_and_falls_back():
    loop = asyncio.get_running_loop()
    service = real_routes.RealRouteService()
    record = _fake_record(loop.time(), sync_remaining=0.05)
    source = _fake_source("tmap")
    mock_collect = AsyncMock()

    with patch.object(route_crowding, "collect_v2_comparison", mock_collect):
        summary = await service._collect_crowd_v2(record, source, inline_summary=False)

    mock_collect.assert_not_called()
    assert summary["crowd_collection_diagnostics"]["crowd_time_budget_ms"] == 0.0
    assert summary["crowd_comparison_status"] == "insufficient"


@pytest.mark.asyncio
async def test_collect_v2_comparison_handles_tail_latency_within_3s_and_timeout_fallback():
    candidates = [{"candidate_id": "c1", "duration_min": 26, "transfers": 1, "walk_m": 93}]

    async def slow_then_timeout(*args, **kwargs):
        raise TimeoutError("simulated >3.0s timeout")

    with (
        patch("api.services.seoul_crowd.uses_real_crowd", return_value=True),
        patch.object(route_crowding, "collect_walk_and_station_population_evidence", side_effect=slow_then_timeout),
    ):
        res = await route_crowding.collect_v2_comparison(candidates, provider="kakao")

    assert res["reason"] == "population_collection_timeout"
    assert res["crowd_comparison_status"] == "insufficient"
