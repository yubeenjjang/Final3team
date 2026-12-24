"""Run the nine scoped Auto-Healing scenarios in a dedicated worker process."""

import asyncio
import logging
import os
import signal

from fastapi.encoders import jsonable_encoder
from redis.asyncio import Redis
from sqlalchemy import text

from api.healing.local_recovery_trial import LocalRecoveryTrial
from api.jobs.scoped_recovery_trial import ClaimedTrial, ScopedRecoveryTrialRunner, TrialEnded, TrialObservation
from api.services import healing
from api.services.worker_recovery_trial import WorkerScenario
from shared.db.session import service_db_session, user_db_session

SCENARIOS: tuple[WorkerScenario, ...] = (
    "A1", "DEMO_A1", "DEMO_A2", "DEMO_B1", "DEMO_B2",
    "DEMO_C1", "DEMO_C2", "DEMO_D1", "DEMO_F1",
)
TRIAL_DB = "noldaga_worker_trial"
TRIAL_REDIS = "redis://worker-trial-redis:6379/0"
_LOG = logging.getLogger(__name__)


def check_database() -> None:
    with service_db_session() as db:
        name, table = db.execute(text(
            "SELECT current_database(), to_regclass('public.incident_logs')"
        )).one()
        if name != TRIAL_DB or table is None:
            raise RuntimeError("Dedicated trial database is unavailable or has not been migrated")


async def query_trial_preference(delay: float) -> tuple[str, ...]:
    async with asyncio.timeout(2), user_db_session() as db:
        if await db.scalar(text("SELECT current_database()")) != TRIAL_DB:
            raise RuntimeError("Unexpected database for F-1")
        result = await db.scalar(
            text("SELECT 'family_relaxed' FROM pg_sleep(:delay)"), {"delay": delay},
        )
        return (result,)


async def snapshot(trial: LocalRecoveryTrial) -> TrialObservation:
    state = trial.snapshot()
    incident_id = state.get("incident_id")
    if incident_id:
        detail = await asyncio.to_thread(healing.incident_detail, incident_id)
        state["incident_detail"] = detail.model_dump(mode="json")
    return TrialObservation(jsonable_encoder(state), [], jsonable_encoder(trial.telemetry.snapshot()))


async def execute(claim: ClaimedTrial) -> TrialObservation:
    record = claim.record
    request = record.request
    trial = LocalRecoveryTrial(
        scenario=request.scenario, duration_s=request.duration_s,
        warning_only=request.warning_only, skip_warning=request.skip_warning,
        trial_id=record.trial_id, deadline_at=record.expires_at,
        database_query=query_trial_preference,
        request_loop=asyncio.get_running_loop(),
    )
    task = asyncio.create_task(asyncio.to_thread(trial.execute, request.actor_user_id))
    try:
        while not task.done():
            try:
                await claim.check_active()
                observed = await snapshot(trial)
                if observed.result["status"] == "running":
                    await claim.publish(observed)
            except TrialEnded:
                if healing.now() < record.expires_at:
                    trial.stop()
                break
            await asyncio.wait({task}, timeout=0.75)
    finally:
        if not task.done() and healing.now() < record.expires_at:
            trial.stop()
        await asyncio.shield(task)
    return await snapshot(trial)


async def main() -> None:
    required = {
        "APP_ENV": "local", "HEALING_LAB_ENABLED": "true", "ROUTE_PROVIDER": "mock",
        "FESTIVAL_DATA": "mock", "ASSISTANT_PROVIDER": "mock", "DB_HOST": "db",
        "DB_NAME": TRIAL_DB, "REDIS_URL": TRIAL_REDIS,
    }
    if any(os.environ.get(key) != value for key, value in required.items()):
        raise RuntimeError("Dedicated trial settings are required")
    await asyncio.to_thread(check_database)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    async with Redis.from_url(TRIAL_REDIS, socket_connect_timeout=2, socket_timeout=2) as redis:
        await redis.ping()
        _LOG.info("Isolated Auto-Healing trial worker started")
        await ScopedRecoveryTrialRunner(redis, dict.fromkeys(SCENARIOS, execute)).run(stop)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
