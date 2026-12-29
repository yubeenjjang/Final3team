import asyncio
import os
import logging
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from api.deps import CurrentUser, require_role
from api.errors import ApiError
from api.healing import executor
from api.healing.local_recovery_trial import LocalRecoveryTrial, TrialScenario, TrialTelemetry, run_normal_traffic
from api.services import worker_recovery_trial
from api.services.api_integration_status import IntegrationStatus, list_integrations

TrialAdmin = Annotated[CurrentUser, Depends(require_role("admin"))]

router = APIRouter(prefix='/admin/operations')
_tasks = set()
_lock = asyncio.Lock()
_latest_trial: LocalRecoveryTrial | None = None
_local_trial_task: asyncio.Task | None = None
_traffic = TrialTelemetry()
_traffic_task: asyncio.Task | None = None
_traffic_stop: asyncio.Event | None = None
_traffic_failed = False
_LOG = logging.getLogger(__name__)


def _trial_pauses_normal_traffic() -> bool:
    if any(task is not _local_trial_task and not task.done() for task in _tasks):
        return True
    return bool(_local_trial_task and not _local_trial_task.done()
                and _latest_trial and _latest_trial.pauses_normal_traffic())


async def _normal_traffic(stop: asyncio.Event) -> None:
    global _traffic_failed
    try:
        await run_normal_traffic(_traffic, stop, _trial_pauses_normal_traffic)
    except TimeoutError:
        return
    except Exception:
        _traffic_failed = True
        _LOG.exception("Isolated normal-traffic collection failed")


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


def _allowed_trial_scenarios() -> list[str]:
    from api.healing.f1_trial_runtime import F1_TRIAL_SCENARIO, f1_trial_enabled

    if _local_trial_enabled():
        return [
            "A1", "A2", "B1", "B2", "B3", "B4", "B5", "C",
            "DEMO_A1", "DEMO_A2", "DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2",
            "DEMO_D1", "DEMO_F1",
        ]
    if f1_trial_enabled():
        return [F1_TRIAL_SCENARIO]
    return []


def _use_worker_trial() -> bool:
    if os.environ.get("APP_ENV") != "prod":
        return False
    worker_configured = bool(
        os.getenv("HEALING_WORKER_TRIAL_URL", "").strip()
        and os.getenv("HEALING_WORKER_TRIAL_TOKEN", "").strip()
    )
    return worker_configured or not _allowed_trial_scenarios()


@router.post("/local-recovery-trial/traffic/{action}", status_code=202)
async def control_normal_traffic(_: TrialAdmin, action: str):
    global _traffic_task, _traffic_stop, _traffic_failed
    if not _local_trial_enabled():
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 장애 시험이 비활성 상태입니다.")
    if action not in {"start", "stop"}:
        raise ApiError(422, "VALIDATION_ERROR", "정상 요청 시험 제어를 확인해 주세요.")
    async with _lock:
        if action == "stop":
            if _traffic_stop:
                _traffic_stop.set()
        elif not _traffic_task or _traffic_task.done():
            _traffic_failed = False
            _traffic_stop = asyncio.Event()
            _traffic_task = asyncio.create_task(_normal_traffic(_traffic_stop))
    return {"accepted": True}


@router.get("/local-recovery-trial")
async def local_trial_status(_: TrialAdmin):
    if _use_worker_trial():
        return await worker_recovery_trial.status()
    allowed = _allowed_trial_scenarios()
    enabled = bool(allowed)
    local_only = _local_trial_enabled()
    trial = _latest_trial if enabled else None
    traffic_active = bool(local_only and _traffic_task and not _traffic_task.done())
    return {"available": enabled, "allowed_scenarios": allowed,
            "model_available": enabled and bool(os.getenv("OPENAI_API_KEY")),
            "trial": trial.snapshot() if trial else None,
            "traffic_active": traffic_active, "traffic_failed": local_only and _traffic_failed,
            "normal_points": _traffic.snapshot() if local_only else [],
            "trial_points": trial.telemetry.snapshot() if trial else [],
            }


@router.get("/local-recovery-trial/history")
async def worker_trial_history(_: TrialAdmin) -> worker_recovery_trial.WorkerTrialHistory:
    if _use_worker_trial():
        history = await worker_recovery_trial.history()
        if history.available:
            return history
    raise ApiError(403, "HEALING_LAB_DISABLED", "격리 워커 시험 기록이 비활성 상태입니다.")


@router.post("/local-recovery-trial", status_code=202)
async def start_local_trial(admin: TrialAdmin, body: LocalTrialRequest):
    global _latest_trial, _local_trial_task
    if _use_worker_trial():
        if body.warning_only and body.skip_warning:
            raise HTTPException(status_code=422, detail="두 시험 흐름을 동시에 선택할 수 없습니다.")
        if body.judge_mode != "rules":
            raise ApiError(422, "VALIDATION_ERROR", "AWS 워커 시험은 관측 규칙 모드로 실행해 주세요.")
        return await worker_recovery_trial.start(body.model_dump(), str(admin.claims.user_id))
    allowed = _allowed_trial_scenarios()
    if body.scenario not in allowed:
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 장애 시험이 비활성 상태입니다.")
    if body.scenario.startswith("DEMO_") and body.judge_mode != "rules":
        raise ApiError(422, "VALIDATION_ERROR", "축제 격리 시연은 관측 규칙 모드로 실행해 주세요.")
    if body.judge_mode == "model" and not os.getenv("OPENAI_API_KEY"):
        raise ApiError(409, "HEALING_MODEL_UNAVAILABLE", "로컬 모델 연결을 확인해 주세요.")
    async with _lock:
        if any(not task.done() for task in _tasks):
            raise ApiError(409, "HEALING_LAB_BUSY", "다른 시험이 진행 중입니다.")
        if body.warning_only and body.skip_warning:
            raise HTTPException(status_code=422, detail="두 시험 흐름을 동시에 선택할 수 없습니다.")
        trial = LocalRecoveryTrial(scenario=body.scenario, duration_s=body.duration_s,
                                   judge_mode=body.judge_mode, warning_only=body.warning_only, skip_warning=body.skip_warning,
                                   request_loop=asyncio.get_running_loop())
        _latest_trial = trial
        task = asyncio.create_task(asyncio.to_thread(trial.execute, admin.claims.user_id))
        _local_trial_task = task
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return {"available": True, "allowed_scenarios": allowed, "trial": trial.snapshot()}


@router.post("/local-recovery-trial/{trial_id}/stop", status_code=202)
async def stop_local_trial(admin: TrialAdmin, trial_id: UUID):
    if _use_worker_trial():
        return await worker_recovery_trial.stop(str(trial_id), str(admin.claims.user_id))
    if not _allowed_trial_scenarios():
        raise ApiError(403, "HEALING_LAB_DISABLED", "로컬 모의 장애 시험이 비활성 상태입니다.")
    async with _lock:
        trial = _latest_trial
        if trial is None or trial.trial_id != trial_id:
            raise ApiError(404, "HEALING_TRIAL_NOT_FOUND", "현재 시험을 찾을 수 없습니다.")
        if not trial.stop():
            raise ApiError(409, "HEALING_TRIAL_NOT_RUNNING", "실행 중인 시험만 중단할 수 있습니다.")
    return {"accepted": True}
