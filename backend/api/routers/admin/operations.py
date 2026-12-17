import asyncio
import os
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from api.deps import CurrentUser, require_role
from api.errors import ApiError
from api.healing import executor
from api.healing.local_recovery_trial import LocalRecoveryTrial, TrialScenario
from api.services.api_integration_status import IntegrationStatus, list_integrations

TrialAdmin = Annotated[CurrentUser, Depends(require_role("admin"))]

router = APIRouter(prefix='/admin/operations')
_tasks = set()
_lock = asyncio.Lock()
_latest_trial: LocalRecoveryTrial | None = None

@router.get("/api-status", response_model=list[IntegrationStatus])
def api_status(_: TrialAdmin) -> list[IntegrationStatus]:
    return list_integrations()


class ScenarioRequest(BaseModel):
    scenario: Literal['A1', 'A2'] = 'A1'

class LocalTrialRequest(BaseModel):
    scenario: TrialScenario = "A2"
    duration_s: Literal[30, 90, 120, 180] = 120
    judge_mode: Literal["rules", "model"] = "rules"
    warning_only: bool = False
    skip_warning: bool = False


def require_local_lab(_: TrialAdmin) -> None:
    if os.environ.get("APP_ENV") != "local" or os.environ.get("HEALING_LAB_ENABLED") != "true":
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 시험이 비활성 상태입니다.")

@router.get('/runs', dependencies=[Depends(require_local_lab)])
async def runs():
    return executor.history()

@router.get('/runs/{run_id}', dependencies=[Depends(require_local_lab)])
async def detail(run_id: str):
    run = executor.read(run_id)
    if run is None:
        raise HTTPException(404, '실행 기록을 찾을 수 없습니다.')
    return run

@router.post('/runs', status_code=202, dependencies=[Depends(require_local_lab)])
async def start(body: ScenarioRequest):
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
    return {"available": enabled, "model_available": enabled and bool(os.getenv("OPENAI_API_KEY")),
            "trial": _latest_trial.snapshot() if enabled and _latest_trial else None}


@router.post("/local-recovery-trial", status_code=202)
async def start_local_trial(admin: TrialAdmin, body: LocalTrialRequest):
    global _latest_trial
    if not _local_trial_enabled():
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 장애 시험이 비활성 상태입니다.")
    if body.judge_mode == "model" and not os.getenv("OPENAI_API_KEY"):
        raise ApiError(409, "HEALING_MODEL_UNAVAILABLE", "로컬 모델 연결을 확인해 주세요.")
    async with _lock:
        if any(not task.done() for task in _tasks):
            raise ApiError(409, "HEALING_LAB_BUSY", "다른 시험이 진행 중입니다.")
        if body.warning_only and body.skip_warning:
            raise HTTPException(status_code=422, detail="두 시험 흐름을 동시에 선택할 수 없습니다.")
        trial = LocalRecoveryTrial(scenario=body.scenario, duration_s=body.duration_s,
                                   judge_mode=body.judge_mode, warning_only=body.warning_only, skip_warning=body.skip_warning)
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
