import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

STORE = Path(os.environ.get('HEALING_RUNS_DIR') or Path(__file__).resolve().parents[2] / '.healing-runs')

def save(run):
    STORE.mkdir(exist_ok=True)
    target = STORE / (run['id'] + '.json')
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps(run, ensure_ascii=False), encoding='utf-8')
    temp.replace(target)

def read(run_id):
    if not run_id.startswith('heal_') or not run_id[5:].isalnum():
        return None
    path = STORE / (run_id + '.json')
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

def history():
    if not STORE.exists():
        return []
    return sorted([json.loads(p.read_text(encoding='utf-8')) for p in STORE.glob('heal_*.json')], key=lambda r: r['started_at'], reverse=True)[:50]

async def benchmark(scenario, recovered):
    active = 0
    calls = 0
    peak = 0
    semaphore = asyncio.Semaphore(4)
    tasks = {}
    async def provider(key):
        nonlocal active, calls, peak
        calls += 1
        active += 1
        peak = max(peak, active)
        overloaded = active > 4
        try:
            await asyncio.sleep(.12 if not overloaded else .3)
            return {'key': key, 'valid': not overloaded}
        finally:
            active -= 1
    async def limited(key):
        async with semaphore:
            return await provider(key)
    async def request(index):
        key = 'same-route' if scenario == 'A1' else f'route-{index}'
        start = time.perf_counter()
        if recovered and scenario == 'A1':
            if key not in tasks:
                tasks[key] = asyncio.create_task(provider(key))
            result = await asyncio.shield(tasks[key])
        elif recovered:
            result = await limited(key)
        else:
            result = await provider(key)
        return result['valid'] and result['key'] == key, (time.perf_counter() - start) * 1000
    results = await asyncio.gather(*(request(i) for i in range(24)))
    return {'requests': 24, 'successes': sum(ok for ok, _ in results), 'success_rate': round(sum(ok for ok, _ in results) / 24 * 100, 1), 'mean_ms': round(sum(ms for _, ms in results) / 24, 1), 'provider_calls': calls, 'peak_concurrency': peak, 'merged': 24 - calls}

async def execute(run):
    async def stage(name, inputs, action):
        event = {'name': name, 'status': 'running', 'started_at': datetime.now(timezone.utc).isoformat(), 'input': inputs}
        run['trace'].append(event)
        save(run)
        started = time.perf_counter()
        try:
            output = await action()
            event.update(status='completed', output=output)
            return output
        except Exception:
            event.update(status='failed', output={'error': '단계 실행 실패'})
            raise
        finally:
            event['duration_ms'] = round((time.perf_counter() - started) * 1000, 1)
            event['ended_at'] = datetime.now(timezone.utc).isoformat()
            save(run)
    async def value(data):
        return data
    try:
        before = await stage('Monitoring · 복구 전 부하 측정', {'requests': 24, 'capacity': 4}, lambda: benchmark(run['scenario'], False))
        diagnosis = await stage('Diagnosis · 규칙 기반 진단', before, lambda: value({'cause': '동일 요청 중복 처리' if run['scenario'] == 'A1' else '서로 다른 요청의 동시 처리 초과', 'duplicate_ratio': 23 / 24 if run['scenario'] == 'A1' else 0, 'evidence': '24개 요청에서 공급원 동시 처리 한도 4 초과 및 유효 응답 실패 관측', 'engine': 'deterministic_rules'}))
        policy = await stage('Recovery · 조치 선택과 정책 검증', diagnosis, lambda: value({'action': 'singleflight' if run['scenario'] == 'A1' else 'bounded_concurrency', 'allowed': True, 'scope': '이 실행의 모의 공급원에만 적용', 'reason': '동일 키의 진행 중 작업 공유' if run['scenario'] == 'A1' else '동시 실행 4개 제한, 나머지 요청 대기'}))
        after = await stage('Executor · 복구 적용 후 동일 부하 측정', policy, lambda: benchmark(run['scenario'], True))
        verified = await stage('Verify · 결과 검증', {'before': before, 'after': after}, lambda: value({'passed': after['successes'] == 24 and after['peak_concurrency'] <= 4, 'criterion': '24개 요청 결과 유효 및 공급원 동시 실행 4 이하', 'before': before, 'after': after}))
        run.update(status='completed' if verified['passed'] else 'verification_failed', result=verified)
    except Exception:
        run.update(status='failed', error='실행 중 오류가 발생했습니다. 트레이스를 확인하세요.')
    finally:
        run['ended_at'] = datetime.now(timezone.utc).isoformat()
        save(run)

def create(scenario):
    run = {'id': 'heal_' + uuid4().hex, 'scenario': scenario, 'status': 'running', 'started_at': datetime.now(timezone.utc).isoformat(), 'trace': [], 'scope': 'isolated_mock_provider', 'engine': 'deterministic_rules'}
    save(run)
    return run
