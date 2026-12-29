"""Consume bounded trials from the private Redis used by the admin controller."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID, uuid4

from redis.asyncio import Redis
from redis.exceptions import WatchError

from api.services.worker_recovery_trial import WorkerScenario
from api.worker_trial_control import (
    CAPABILITIES_KEY, TRIAL_KEY, Capabilities, TrialRecord, enqueue_trial_history, now,
)


@dataclass(frozen=True)
class TrialObservation:
    result: dict
    normal_points: list[dict]
    trial_points: list[dict]


class TrialEnded(Exception):
    """The controller deadline expired, a stop was requested, or the claim was lost."""


class ClaimedTrial:
    def __init__(self, redis: Redis, record: TrialRecord, claim_id: UUID) -> None:
        self.redis = redis
        self.record = record
        self.claim_id = claim_id

    def owns(self, current: TrialRecord | None) -> bool:
        return bool(current and current.trial_id == self.record.trial_id and current.claim_id == self.claim_id)

    async def check_active(self) -> None:
        raw = await self.redis.get(TRIAL_KEY)
        current = TrialRecord.model_validate_json(raw) if raw else None
        if not self.owns(current) or not current.active() or current.stop_requested_at is not None:
            raise TrialEnded

    async def publish(self, observation: TrialObservation, *, finished: bool = False) -> None:
        for _ in range(3):
            try:
                async with self.redis.pipeline() as transaction:
                    await transaction.watch(TRIAL_KEY)
                    raw = await transaction.get(TRIAL_KEY)
                    current = TrialRecord.model_validate_json(raw) if raw else None
                    if current is None or not self.owns(current):
                        raise TrialEnded
                    if finished and current.result is not None and current.result.get("status") != "running":
                        return
                    if not finished and (not current.active() or current.stop_requested_at is not None):
                        raise TrialEnded
                    status = observation.result.get("status")
                    if finished and status not in {"completed", "stopped", "expired", "failed"}:
                        raise ValueError("A finished trial requires an explicit terminal status")
                    if not finished and status != "running":
                        raise ValueError("A progress update requires running status")
                    current.result = observation.result
                    current.normal_points = observation.normal_points
                    current.trial_points = observation.trial_points
                    transaction.multi()
                    transaction.set(TRIAL_KEY, current.model_dump_json(), keepttl=True)
                    if finished:
                        enqueue_trial_history(transaction, current)
                    await transaction.execute()
                    return
            except WatchError:
                continue
        raise TrialEnded


Execute = Callable[[ClaimedTrial], Awaitable[TrialObservation]]


class ScopedRecoveryTrialRunner:
    """Only register executors with dedicated targets and a scoped recovery policy."""

    def __init__(self, redis: Redis, executors: Mapping[WorkerScenario, Execute]) -> None:
        self.redis = redis
        self.executors = dict(executors)

    async def _heartbeat(self, stop: asyncio.Event) -> None:
        capabilities = Capabilities(
            supported_scenarios=list(self.executors), isolation_verified=True,
        )
        while not stop.is_set():
            await self.redis.set(CAPABILITIES_KEY, capabilities.model_dump_json(), ex=12)
            try:
                await asyncio.wait_for(stop.wait(), timeout=4)
            except TimeoutError:
                continue

    async def _claim(self) -> ClaimedTrial | None:
        try:
            async with self.redis.pipeline() as transaction:
                await transaction.watch(TRIAL_KEY)
                raw = await transaction.get(TRIAL_KEY)
                record = TrialRecord.model_validate_json(raw) if raw else None
                if (record is None or record.claim_id is not None or record.stop_requested_at is not None
                        or not record.active() or record.request.scenario not in self.executors):
                    return None
                claim_id = uuid4()
                record.claim_id = claim_id
                transaction.multi()
                transaction.set(TRIAL_KEY, record.model_dump_json(), keepttl=True)
                await transaction.execute()
                return ClaimedTrial(self.redis, record, claim_id)
        except WatchError:
            return None

    async def run(self, stop: asyncio.Event) -> None:
        if not self.executors:
            raise ValueError("No isolated trial executors are registered")
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._heartbeat(stop))
            while not stop.is_set():
                trial = await self._claim()
                if trial is None:
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=1)
                    except TimeoutError:
                        continue
                    continue
                try:
                    await trial.check_active()
                    # Give an executor time to report teardown after the fault deadline.
                    async with asyncio.timeout(max(0, (trial.record.expires_at - now()).total_seconds()) + 20):
                        observation = await self.executors[trial.record.request.scenario](trial)
                    await trial.publish(observation, finished=True)
                except (TrialEnded, TimeoutError):
                    # Preserve the last real observation. Only an executor with
                    # release evidence can report that the fault was removed.
                    continue
