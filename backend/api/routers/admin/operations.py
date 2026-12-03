import asyncio
import os
from typing import Literal
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel
from api.healing import executor

router = APIRouter(prefix='/admin/operations')
_tasks = set()
_lock = asyncio.Lock()

class ScenarioRequest(BaseModel):
    scenario: Literal['A1', 'A2'] = 'A1'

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
