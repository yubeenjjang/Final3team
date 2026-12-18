"""STEP 5-3 restart, expiry, and production startup regressions."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from redis.asyncio import Redis

from api.healing.r2_runtime import enable_r2_toggle, get_r2_toggle_record
from api.jobs.healing_worker import AutoHealingWorker, resolve_worker_judges
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import (
    _create_live_overload_incident, _make_fixed_judges,
)


def test_empty_judge_mode_uses_environment_default_without_llm_request():
    diagnosis, recovery = resolve_worker_judges(
        app_env="prod", judge_mode="", api_key="test-only-key", model="configured-model",
    )
    assert callable(diagnosis) and callable(recovery)
    diagnosis, recovery = resolve_worker_judges(app_env="local", judge_mode="")
    assert diagnosis({"metric_id": "rqm_1"})["cause"] == "capacity"


def test_claimed_toggle_keeps_original_application_time_after_restart(
    isolated_healing_db, ephemeral_redis_url,
):
    incident_id, _ = _create_live_overload_incident(minutes_ago=25)
    calls = {"diagnosis": 0, "recovery": 0}
    diagnosis, recovery = _make_fixed_judges(calls)
    active_key = f"policy:route:active:step53:{uuid4().hex[:8]}"
    prefix = f"r2:step53:{uuid4().hex[:8]}:"

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            first = AutoHealingWorker(worker_id="step53-first", redis=redis,
                                      diagnosis_judge=diagnosis, recovery_judge=recovery,
                                      active_key=active_key, key_prefix=prefix)
            submitted = await first.process_one_incident()
            assert submitted.status == "submitted"
            claimed = first.service.claim_reservation(submitted.attempt_id)
            assert claimed["status"] == "claimed"
            applied_at = datetime.now(timezone.utc)
            await enable_r2_toggle(redis, attempt_id=submitted.attempt_id,
                                   incident_id=incident_id, now=applied_at,
                                   active_key=active_key)
            restarted = AutoHealingWorker(worker_id="step53-restarted", redis=redis,
                                          diagnosis_judge=diagnosis, recovery_judge=recovery,
                                          active_key=active_key, key_prefix=prefix)
            assert await restarted.reconcile_startup() == "adopted_existing_toggle"
            record = await get_r2_toggle_record(redis, active_key=active_key)
            assert record is not None and record.state.enabled_at == applied_at
            receipts = await restarted.process_pending_reservations()
            assert len(receipts) == 1 and receipts[0].status == "recovered_claimed_application"
            assert receipts[0].enabled_at == applied_at

    asyncio.run(run())


def test_expired_applied_attempt_is_found_in_db_and_finalized_without_redis_toggle(
    isolated_healing_db, ephemeral_redis_url,
):
    incident_id, _ = _create_live_overload_incident(minutes_ago=26)
    calls = {"diagnosis": 0, "recovery": 0}
    diagnosis, recovery = _make_fixed_judges(calls)
    active_key = f"policy:route:active:step53-expired:{uuid4().hex[:8]}"
    prefix = f"r2:step53-expired:{uuid4().hex[:8]}:"

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            first = AutoHealingWorker(worker_id="step53-applier", redis=redis,
                                      diagnosis_judge=diagnosis, recovery_judge=recovery,
                                      active_key=active_key, key_prefix=prefix)
            assert (await first.process_one_incident()).status == "submitted"
            applied = (await first.process_pending_reservations())[0]
            assert applied.status == "applied"
            future = applied.enabled_at + timedelta(minutes=7, seconds=5)
            # Simulate Redis safety TTL expiry without touching any shared Redis.
            await redis.delete(active_key)
            restarted = AutoHealingWorker(worker_id="step53-validator", redis=redis,
                                          diagnosis_judge=diagnosis, recovery_judge=recovery,
                                          active_key=active_key, key_prefix=prefix,
                                          clock=lambda: future)
            assert applied.attempt_id in restarted._find_db_pending_r2_attempt_ids()
            receipts = await restarted.validate_active_attempts(evaluated_at=future)
            target = next(item for item in receipts if item.attempt_id == applied.attempt_id)
            assert target.status == "rolled_back_no_effect"
            assert target.incident_closed is True
            assert target.final_mode == "unresolved"

    asyncio.run(run())
