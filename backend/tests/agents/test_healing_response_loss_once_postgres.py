"""Count real Redis activation after lost acknowledgments; mock judges only.

Requires the Healing integration fixtures alongside the worker code. Missing
fixtures are a skip, never evidence of a successful integration run.
"""

import asyncio
import json
from uuid import uuid4
from unittest.mock import patch

import psycopg
import pytest
from redis.asyncio import Redis
from sqlalchemy import text

fixtures = pytest.importorskip("tests.healing.test_w49_w50_step2_execution")
helpers = pytest.importorskip("tests.healing.test_w49_w50_step3_worker")

from api.healing import r2_execution, r2_runtime
from api.jobs.healing_worker import AutoHealingWorker, W48HealingServiceFacade, WorkerCheckpointStore
from api.services import healing

ephemeral_postgres_urls = fixtures.ephemeral_postgres_urls
ephemeral_redis_url = fixtures.ephemeral_redis_url
isolated_healing_db = fixtures.isolated_healing_db


@pytest.fixture(scope="module", autouse=True)
def migration_receipt():
    """Read metadata only on the fixture's migration connection, never the app role."""
    receipt = {}
    apply = fixtures.migrate.apply_migrations

    def capture(dsn):
        result = apply(dsn)
        with psycopg.connect(dsn) as connection:
            versions = [row[0] for row in connection.execute(
                "SELECT version FROM migration_meta.schema_migrations ORDER BY version"
            ).fetchall()]
        assert versions and versions == list(range(1, max(versions) + 1))
        receipt.update(last=max(versions), count=len(versions))
        return result

    with patch.object(fixtures.migrate, "apply_migrations", capture):
        yield receipt


def test_lost_submit_and_apply_ack_replay_enables_r2_exactly_once(
    isolated_healing_db, ephemeral_redis_url, monkeypatch, migration_receipt,
):
    engine, _ = isolated_healing_db
    incident_id, _ = helpers._create_live_overload_incident(minutes_ago=60)
    judge_calls = {"diagnosis": 0, "recovery": 0}
    diagnosis, recovery = helpers._make_fixed_judges(judge_calls)
    prefix = "response-loss-once:" + uuid4().hex + ":"
    active_key = prefix + "active"
    enable_calls, activations, application_calls = [], [], []
    original_enable = r2_runtime.enable_r2_toggle
    original_application = healing.record_application

    async def counted_enable(*args, **kwargs):
        enable_calls.append(kwargs["attempt_id"])
        receipt = await original_enable(*args, **kwargs)
        if receipt.applied:
            activations.append(receipt.state.attempt_id)
        return receipt

    def commit_application_then_lose_ack(attempt_id, **kwargs):
        application_calls.append(attempt_id)
        result = original_application(attempt_id, **kwargs)
        if len(application_calls) == 1:
            raise ConnectionError("test_application_ack_lost_after_commit")
        return result

    monkeypatch.setattr(r2_execution, "enable_r2_toggle", counted_enable)
    monkeypatch.setattr(r2_runtime, "enable_r2_toggle", counted_enable)
    monkeypatch.setattr(healing, "record_application", commit_application_then_lose_ack)

    class LostSubmitAck(W48HealingServiceFacade):
        committed = None
        replay_args = None

        def submit_agent_plan(self, iid, plan, **kwargs):
            self.replay_args = (iid, plan, dict(kwargs))
            self.committed = super().submit_agent_plan(iid, plan, **kwargs)
            raise ConnectionError("test_submit_ack_lost_after_commit")

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            facade = LostSubmitAck()

            def worker(name, service):
                return AutoHealingWorker(
                    worker_id=name, redis=redis, diagnosis_judge=diagnosis,
                    recovery_judge=recovery, service=service,
                    checkpoint_store=WorkerCheckpointStore(redis, key_prefix=prefix),
                    active_key=active_key, key_prefix=prefix,
                )

            first = await worker("ack-loss-first", facade).process_one_incident()
            assert first.status == "failed_released" and facade.committed
            receipt = facade.committed
            attempt_id = receipt["attempt_id"]
            # Dedicated disposable Redis only; no production/development data.
            await redis.flushdb()
            with healing.store.transaction() as db:
                db.execute(text("UPDATE incident_agent_claims SET claimed_at=now()-interval '60 seconds', "
                                "lease_expires_at=now()-interval '5 seconds', "
                                "retry_not_before=now()-interval '1 second' WHERE incident_id=:id"),
                           {"id": incident_id})

            second_service = W48HealingServiceFacade()
            second = worker("ack-loss-second", second_service)
            assert (await second.process_one_incident()).status in ("idle", "already_submitted_in_db")
            # Explicit same-key/body replay after the failed claim is released.
            iid, plan, kwargs = facade.replay_args
            kwargs["claim_token"] = None
            replay = second_service.submit_agent_plan(iid, plan, **kwargs)
            assert (replay["plan_id"], replay["attempt_id"]) == (receipt["plan_id"], attempt_id)

            with pytest.raises(ConnectionError, match="application_ack_lost"):
                await second.process_pending_reservations()
            third = worker("ack-loss-third", W48HealingServiceFacade())
            retry = await third.coordinator.execute_reservation(attempt_id)
            assert retry.status == "already_applied" and retry.attempt_id == attempt_id
            assert await third.process_pending_reservations() == []
            assert await third.process_pending_reservations() == []
            toggle = await r2_runtime.get_active_r2_toggle(redis, active_key=active_key)
            assert toggle is not None and toggle.attempt_id == attempt_id
            assert enable_calls == activations == application_calls == [attempt_id]
            assert judge_calls == {"diagnosis": 1, "recovery": 1}

            with engine.connect() as db:
                counts = {table: db.scalar(text(f"SELECT count(*) FROM public.{table} WHERE incident_id=:id"),
                                            {"id": incident_id})
                          for table in ("recovery_plans", "recovery_reservations", "recovery_attempts")}
                applied = db.scalar(text("SELECT count(*) FROM public.incident_events "
                                         "WHERE incident_id=:id AND note='applied'"), {"id": incident_id})
            assert list(counts.values()) == [1, 1, 1] and applied == 1
            assert migration_receipt
            print(json.dumps({"incident_id": incident_id, "plan_id": receipt["plan_id"],
                              "attempt_id": attempt_id, "same_key_replay_same_ids": True,
                              "counts": counts, "applied_events": applied,
                              "redis_enable_calls": len(enable_calls), "redis_new_activations": len(activations),
                              "record_application_calls": len(application_calls), "judge_calls": judge_calls,
                              "db_schema_last_version": migration_receipt["last"],
                              "db_migration_count": migration_receipt["count"],
                              "model_mode": "fixed", "live_model_calls": 0}))

    asyncio.run(run())
