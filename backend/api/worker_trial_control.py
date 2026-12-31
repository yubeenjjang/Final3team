"""Private control API for a separately scoped Auto-Healing trial runner."""

import hmac
import os
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, model_validator
from redis.exceptions import RedisError, WatchError

from api.services.worker_recovery_trial import (
    WorkerScenario, WorkerTrialHistory, WorkerTrialHistoryItem, WorkerTrialStatus,
)
from shared.redis import get_redis

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
CAPABILITIES_KEY = "healing:worker-trial:v1:capabilities"
TRIAL_KEY = "healing:worker-trial:v1:current"
CURRENT_TRIAL_TTL_SECONDS = 3600
TRIAL_HISTORY_KEY = "healing:worker-trial:v1:history"
TRIAL_HISTORY_LIMIT = 50


class Actor(BaseModel):
    actor_user_id: UUID


class StartTrial(Actor):
    scenario: WorkerScenario
    duration_s: Literal[30, 90, 120, 180]
    judge_mode: Literal["rules"]
    warning_only: bool = False
    skip_warning: bool = False

    @model_validator(mode="after")
    def validate_flow(self):
        if self.warning_only and self.skip_warning:
            raise ValueError("conflicting trial flows")
        return self


class Capabilities(BaseModel):
    supported_scenarios: list[WorkerScenario]
    isolation_verified: Literal[True]


class TrialRecord(BaseModel):
    trial_id: UUID
    request: StartTrial
    expires_at: datetime
    claim_id: UUID | None = None
    stop_requested_at: datetime | None = None
    stop_requested_by: UUID | None = None
    result: dict | None = None
    normal_points: list[dict] = Field(default_factory=list)
    trial_points: list[dict] = Field(default_factory=list)

    def active(self) -> bool:
        return (self.expires_at > now()
                and (self.result is None or self.result.get("status") == "running"))

    def snapshot(self) -> dict:
        trial = {
            "status": "running",
            "injected_at": None,
            "incident_id": None,
            "observed_windows": 0,
            "required_windows": 0,
            "validation_windows": 0,
            "series": [],
            "release_reason": None,
            **(self.result or {}),
            "trial_id": str(self.trial_id),
            "scenario": self.request.scenario,
            "judge_mode": self.request.judge_mode,
            "warning_only": self.request.warning_only,
            "skip_warning": self.request.skip_warning,
            "expires_at": self.expires_at.isoformat(),
        }
        if not self.active() and trial["status"] == "running":
            # The deadline elapsed without the runner reporting a release.
            trial["status"] = "expired"
        return trial


def trial_history_item(record: TrialRecord) -> WorkerTrialHistoryItem | None:
    if record.result is None:
        return None
    status = record.result.get("status")
    if status not in {"completed", "stopped", "expired", "failed"}:
        return None
    flow = "warning" if record.request.warning_only else "sudden" if record.request.skip_warning else "full"
    incident_detail = record.result.get("incident_detail")
    final_mode = incident_detail.get("final_mode") if isinstance(incident_detail, dict) else None
    verified = status == "completed" and (
        record.result.get("latency_verified") is True
        or final_mode in {"normal_recovered", "degraded", "alternate_source", "valid_cache"}
    )
    return WorkerTrialHistoryItem(
        trial_id=record.trial_id,
        scenario=record.request.scenario,
        incident_id=record.result.get("incident_id"),
        status=status,
        flow=flow,
        started_at=record.expires_at - timedelta(seconds=record.request.duration_s),
        released_at=record.result.get("released_at"),
        verified=verified,
        incident_detail=incident_detail,
    )


def enqueue_trial_history(transaction, record: TrialRecord) -> None:
    item = trial_history_item(record)
    if item is not None:
        transaction.lpush(TRIAL_HISTORY_KEY, item.model_dump_json())
        transaction.ltrim(TRIAL_HISTORY_KEY, 0, TRIAL_HISTORY_LIMIT - 1)


def now() -> datetime:
    return datetime.now(timezone.utc)


def authorize(authorization: Annotated[str | None, Header()] = None) -> None:
    token = os.getenv("HEALING_WORKER_TRIAL_TOKEN")
    if not token or not hmac.compare_digest(
        (authorization or "").encode(), f"Bearer {token}".encode(),
    ):
        raise HTTPException(401, "Trial controller authentication required")


def redis_client():
    client = get_redis()
    if client is None:
        raise HTTPException(503, "Trial state store unavailable")
    return client


async def supported_scenarios(store) -> list[WorkerScenario]:
    # A persistent key is not a heartbeat and must never open the controls.
    raw = await store.get(CAPABILITIES_KEY)
    if raw is None or await store.pttl(CAPABILITIES_KEY) <= 0:
        return []
    return Capabilities.model_validate_json(raw).supported_scenarios


def status_response(scenarios: list[WorkerScenario], record: TrialRecord | None) -> WorkerTrialStatus:
    return WorkerTrialStatus(
        available=bool(scenarios) or bool(record and record.active()),
        supported_scenarios=scenarios,
        trial=record.snapshot() if record else None,
        normal_points=record.normal_points if record else [],
        trial_points=record.trial_points if record else [],
    )


@app.get("/trial", dependencies=[Depends(authorize)])
async def status() -> WorkerTrialStatus:
    store = redis_client()
    try:
        raw = await store.get(TRIAL_KEY)
        record = TrialRecord.model_validate_json(raw) if raw else None
        return status_response(await supported_scenarios(store), record)
    except (RedisError, ValueError) as error:
        raise HTTPException(503, "Trial state unavailable") from error


@app.get("/trial/history", dependencies=[Depends(authorize)])
async def history() -> WorkerTrialHistory:
    store = redis_client()
    try:
        async with store.pipeline() as transaction:
            transaction.lrange(TRIAL_HISTORY_KEY, 0, TRIAL_HISTORY_LIMIT - 1)
            transaction.lrange("healing:worker-trial:v1:f1-history", 0, TRIAL_HISTORY_LIMIT - 1)
            transaction.get(TRIAL_KEY)
            rows, legacy_rows, current = await transaction.execute()
        items = [WorkerTrialHistoryItem.model_validate_json(row) for row in [*rows, *legacy_rows]]
        if current:
            # The last result from before the history rollout can still be shown.
            previous = trial_history_item(TrialRecord.model_validate_json(current))
            if previous and all(item.trial_id != previous.trial_id for item in items):
                items.insert(0, previous)
        unique_items = list({item.trial_id: item for item in items}.values())
        unique_items.sort(key=lambda item: item.started_at, reverse=True)
        return WorkerTrialHistory(available=True, items=unique_items[:TRIAL_HISTORY_LIMIT])
    except (RedisError, ValueError) as error:
        raise HTTPException(503, "Trial history unavailable") from error


@app.post("/trial", status_code=202, dependencies=[Depends(authorize)])
async def start(body: StartTrial) -> WorkerTrialStatus:
    store = redis_client()
    try:
        async with store.pipeline() as transaction:
            await transaction.watch(TRIAL_KEY, CAPABILITIES_KEY)
            scenarios = await supported_scenarios(transaction)
            if body.scenario not in scenarios:
                raise HTTPException(409, "Scenario is not ready")
            raw = await transaction.get(TRIAL_KEY)
            if raw and TrialRecord.model_validate_json(raw).active():
                raise HTTPException(409, "A trial is already active")
            record = TrialRecord(
                trial_id=uuid4(), request=body, expires_at=now() + timedelta(seconds=body.duration_s),
            )
            transaction.multi()
            transaction.set(TRIAL_KEY, record.model_dump_json(), ex=CURRENT_TRIAL_TTL_SECONDS)
            await transaction.execute()
    except WatchError as error:
        raise HTTPException(409, "Trial state changed") from error
    except (RedisError, ValueError) as error:
        raise HTTPException(503, "Trial state unavailable") from error
    return status_response(scenarios, record)


@app.post("/trial/{trial_id}/stop", status_code=202, dependencies=[Depends(authorize)])
async def stop(trial_id: UUID, body: Actor) -> dict:
    store = redis_client()
    try:
        async with store.pipeline() as transaction:
            await transaction.watch(TRIAL_KEY)
            raw = await transaction.get(TRIAL_KEY)
            record = TrialRecord.model_validate_json(raw) if raw else None
            if record is None or record.trial_id != trial_id:
                raise HTTPException(404, "Trial not found")
            if record.stop_requested_at is not None:
                return {"accepted": True}
            if not record.active():
                raise HTTPException(409, "Trial is no longer active")
            record.stop_requested_at = now()
            record.stop_requested_by = body.actor_user_id
            if record.claim_id is None:
                record.result = {"status": "stopped", "injected_at": None}
            transaction.multi()
            transaction.set(TRIAL_KEY, record.model_dump_json(), keepttl=True)
            if record.claim_id is None:
                enqueue_trial_history(transaction, record)
            await transaction.execute()
    except WatchError as error:
        raise HTTPException(409, "Trial state changed") from error
    except (RedisError, ValueError) as error:
        raise HTTPException(503, "Trial state unavailable") from error
    return {"accepted": True}
