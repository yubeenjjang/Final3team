import asyncio
import os
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from api.deps import CurrentUser, require_role
from api.errors import ApiError
from api.healing import executor
from api.healing.local_recovery_trial import LocalRecoveryTrial

TrialAdmin = Annotated[CurrentUser, Depends(require_role("admin"))]

router = APIRouter(prefix='/admin/operations')
_tasks = set()
_lock = asyncio.Lock()
_latest_trial: LocalRecoveryTrial | None = None

class ScenarioRequest(BaseModel):
    scenario: Literal['A1', 'A2'] = 'A1'

class LocalTrialRequest(BaseModel):
    scenario: Literal["A1", "A2"] = "A2"
    duration_s: Literal[30, 90, 120, 180] = 120


def authorize(token):
    # Explicit local laboratory opt-in. This credential never authorizes production admin APIs.
    if os.environ.get('HEALING_LAB_ENABLED') != 'true' or token != 'noldaga-local-healing-lab':
        raise HTTPException(403, '로컬 시험 모드가 비활성 상태입니다.')

@router.get('/runs')
async def runs(x_healing_lab: str = Header(default='')):
    authorize(x_healing_lab)
    return executor.history()

@router.get('/runs/{run_id}')
async def detail(run_id: str, x_healing_lab: str = Header(default='')):
    authorize(x_healing_lab)
    run = executor.read(run_id)
    if run is None:
        raise HTTPException(404, '실행 기록을 찾을 수 없습니다.')
    return run

@router.post('/runs', status_code=202)
async def start(body: ScenarioRequest, x_healing_lab: str = Header(default='')):
    authorize(x_healing_lab)
    async with _lock:
        if any(not task.done() for task in _tasks):
            raise HTTPException(409, '이미 실행 중인 시험이 있습니다.')
        run = executor.create(body.scenario)
        task = asyncio.create_task(executor.execute(run))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return run


def _local_trial_enabled() -> bool:
    return (
        os.environ.get("APP_ENV") == "local"
        and os.environ.get("HEALING_LAB_ENABLED") == "true"
        and os.environ.get("ROUTE_PROVIDER") == "mock"
        and os.environ.get("DB_HOST") == "db"
    )


@router.get("/local-recovery-trial")
async def local_trial_status(_: TrialAdmin):
    enabled = _local_trial_enabled()
    return {"available": enabled, "trial": _latest_trial.snapshot() if enabled and _latest_trial else None}


@router.post("/local-recovery-trial", status_code=202)
async def start_local_trial(admin: TrialAdmin, body: LocalTrialRequest):
    global _latest_trial
    if not _local_trial_enabled():
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 장애 시험이 비활성 상태입니다.")
    async with _lock:
        if any(not task.done() for task in _tasks):
            raise ApiError(409, "HEALING_LAB_BUSY", "다른 시험이 진행 중입니다.")
        trial = LocalRecoveryTrial(scenario=body.scenario, duration_s=body.duration_s)
        _latest_trial = trial
        task = asyncio.create_task(asyncio.to_thread(trial.execute, admin.claims.user_id))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return {"available": True, "trial": trial.snapshot()}


@router.post("/local-recovery-trial/{trial_id}/stop", status_code=202)
async def stop_local_trial(_: TrialAdmin, trial_id: UUID):
    if not _local_trial_enabled():
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 장애 시험이 비활성 상태입니다.")
    async with _lock:
        trial = _latest_trial
        if trial is None or trial.trial_id != trial_id:
            raise ApiError(404, "HEALING_TRIAL_NOT_FOUND", "현재 시험을 찾을 수 없습니다.")
        if not trial.stop():
            raise ApiError(409, "HEALING_TRIAL_NOT_RUNNING", "실행 중인 시험만 중단할 수 있습니다.")
    return {"accepted": True}
