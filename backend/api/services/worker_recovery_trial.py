"""Admin API client for the private Auto-Healing worker trial controller."""

import os
from datetime import datetime
from uuid import UUID
from typing import Literal

import httpx2
from pydantic import BaseModel, Field, ValidationError

from api.errors import ApiError

_WORKER_TRIAL_URL = "http://worker-trial-control:8000/trial"

WorkerScenario = Literal[
    "A1", "DEMO_A1", "DEMO_A2", "DEMO_B1", "DEMO_B2",
    "DEMO_C1", "DEMO_C2", "DEMO_D1", "DEMO_F1",
]


class WorkerTrialStatus(BaseModel):
    available: bool
    supported_scenarios: list[WorkerScenario] = Field(default_factory=list)
    trial: dict | None = None
    normal_points: list[dict] = Field(default_factory=list)
    trial_points: list[dict] = Field(default_factory=list)


class WorkerTrialHistoryItem(BaseModel):
    trial_id: UUID
    scenario: WorkerScenario = "DEMO_F1"
    incident_id: str | None = None
    status: Literal["completed", "stopped", "expired", "failed"]
    flow: Literal["warning", "full", "sudden"]
    started_at: datetime
    released_at: datetime | None = None
    verified: bool = False
    incident_detail: dict | None = None


class WorkerTrialHistory(BaseModel):
    available: bool
    items: list[WorkerTrialHistoryItem] = Field(default_factory=list)


def _connection_token() -> str | None:
    url = os.getenv("HEALING_WORKER_TRIAL_URL", "").strip().removesuffix("/")
    token = os.getenv("HEALING_WORKER_TRIAL_TOKEN", "").strip()
    return token if url == _WORKER_TRIAL_URL and token else None


def _unavailable() -> ApiError:
    return ApiError(503, "HEALING_WORKER_TRIAL_UNAVAILABLE", "AWS 워커 시험 제어에 연결할 수 없습니다.", True)


async def _request(method: str, suffix: str = "", body: dict | None = None) -> dict:
    token = _connection_token()
    if token is None:
        raise _unavailable()
    try:
        async with httpx2.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False) as client:
            response = await client.request(
                method, _WORKER_TRIAL_URL + suffix, json=body, headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code == 409:
            raise ApiError(409, "HEALING_WORKER_TRIAL_CONFLICT", "시험 상태가 바뀌었습니다. 화면을 새로고침해 주세요.")
        if response.status_code == 404 and suffix:
            raise ApiError(404, "HEALING_TRIAL_NOT_FOUND", "현재 시험을 찾을 수 없습니다.")
        response.raise_for_status()
        result = response.json()
    except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        raise _unavailable() from error
    if not isinstance(result, dict):
        raise _unavailable()
    return result


def _status_payload(result: dict) -> dict:
    try:
        status = WorkerTrialStatus.model_validate(result)
    except ValidationError as error:
        raise _unavailable() from error
    return {**status.model_dump(), "mode": "worker", "model_available": False}


async def status() -> dict:
    if _connection_token() is None:
        return _status_payload({"available": False})
    return _status_payload(await _request("GET"))


async def history() -> WorkerTrialHistory:
    if _connection_token() is None:
        return WorkerTrialHistory(available=False)
    try:
        return WorkerTrialHistory.model_validate(await _request("GET", "/history"))
    except ValidationError as error:
        raise _unavailable() from error


async def start(body: dict, actor_user_id: str) -> dict:
    current = await status()
    if not current["available"]:
        raise _unavailable()
    if body["scenario"] not in current["supported_scenarios"]:
        raise ApiError(422, "HEALING_WORKER_SCENARIO_UNAVAILABLE", "AWS 워커에 연결된 장애 유형을 선택해 주세요.")
    started = _status_payload(await _request("POST", body={**body, "actor_user_id": actor_user_id}))
    if not started["trial"]:
        raise _unavailable()
    return started


async def stop(trial_id: str, actor_user_id: str) -> dict:
    stopped = await _request("POST", f"/{trial_id}/stop", {"actor_user_id": actor_user_id})
    if stopped.get("accepted") is not True:
        raise _unavailable()
    return {"accepted": True}
