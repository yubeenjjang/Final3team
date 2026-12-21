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

class CrowdTrialProbe:
    """Send reads through SeoulCrowdService using a private, network-free transport."""

    def __init__(self, scenario: str, *, transient: bool = False) -> None:
        import httpx2
        from api.providers.seoul_citydata import SeoulCityData
        from api.services.seoul_areas import load_catalog
        from api.services.seoul_crowd import SeoulCrowdService

        self.scenario = scenario
        self.transient = transient
        self.circuit = None
        self.area = load_catalog().areas[0]
        self.fault_active = False
        self.calls = 0
        self.signal = None
        self.baseline = None
        provider = SeoulCityData(transport=httpx2.MockTransport(self._respond), isolated_trial=True)
        self.service = SeoulCrowdService(provider)

    async def _respond(self, request):
        import httpx2
        from datetime import timedelta
        from api.providers.route_base import KST

        self.calls += 1
        mode = self.scenario if self.fault_active else None
        if mode == "B1":
            self.signal = "connect"
            raise httpx2.ConnectError("local provider unavailable", request=request)
        if mode == "B3":
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                self.signal = "timeout"
                raise
        status = {"B2": 500, "B4": 429}.get(mode, 200)
        if mode == "B2" and self.transient and self.calls > 1:
            status = 200
        if status != 200:
            response = httpx2.Response(status)
            self.signal = "rate_limited" if response.status_code == 429 else "server_error"
            return response

        observed = datetime.now(KST) - timedelta(minutes=75 if mode == "B5" else 1)
        return httpx2.Response(200, json={
            "RESULT": {"RESULT.CODE": "INFO-000"},
            "SeoulRtd.citydata_ppltn": [{
                "AREA_CD": self.area.code, "AREA_NM": self.area.name, "AREA_CONGEST_LVL": "보통",
                "AREA_CONGEST_MSG": "격리 시험 관측", "PPLTN_TIME": observed.strftime("%Y-%m-%d %H:%M"),
                "REPLACE_YN": "N", "AREA_PPLTN_MIN": 1000, "AREA_PPLTN_MAX": 1200,
            }],
        })

    async def warm(self):
        self.baseline = await self.service.get_trial_area(self.area)
        if self.baseline.status != "ok":
            raise RuntimeError("Local crowd baseline was unavailable")
        self.fault_active = True

    def activate_circuit(self) -> None:
        from api.services.seoul_crowd import TrialCrowdCircuit

        self.circuit = TrialCrowdCircuit()

    async def observe(self, recovered: bool = False, *, action: str | None = None) -> dict:
        self.calls = 0
        self.signal = None
        counts: dict[str, int] = {}
        started = time.perf_counter()
        fallback = self.baseline if recovered and action != "bounded_retry" else None
        observation = await self.service.get_trial_area(
            self.area, fallback=fallback, retry_once=action == "bounded_retry",
            circuit=self.circuit if action == "circuit_breaker" else None, action_counts=counts,
        )
        signal = "circuit_open" if counts.get("blocked_calls") else self.signal
        if signal is None and (observation.status == "stale" or observation.last_success_used):
            signal = "stale"
        if signal is None and observation.status != "ok":
            signal = "unavailable"
        return {
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "valid": observation.status == "ok",
            "signal": signal,
            "calls": self.calls,
            "fallback": observation.last_success_used,
            "action_counts": counts,
        }


class FestivalProviderTrial:
    """Isolated HTTP suppliers with equivalent transit and independent evidence fixtures."""

    def __init__(self, *, route_switch: bool):
        self.route_switch = route_switch
        self.sources = ("TMAP", "카카오") if route_switch else ("혼잡 정보 A", "혼잡 정보 B", "혼잡 정보 C")

    async def observe(self, *, fault: str, action: str | None = None) -> dict:
        import httpx2

        async def respond(request):
            index = int(request.url.path.strip("/"))
            if index == 0 and fault == "stop":
                raise httpx2.ConnectError("isolated supplier failure", request=request)
            await asyncio.sleep(.65 if index == 0 and fault == "slow" else .08)
            payload = ({"mode": "transit", "stops": ["출발", "도착"]} if self.route_switch
                       else {"source": index, "observed_at": datetime.now(timezone.utc).isoformat(),
                             "route_scores": {"trial-route-1": 1 + index, "trial-route-2": 4 - index}})
            return httpx2.Response(200, json=payload)

        async def measure(client, index):
            start = time.perf_counter()
            signal = None
            payload = None
            try:
                async with asyncio.timeout(.35):
                    response = await client.get(f"/{index}")
                    response.raise_for_status()
                    payload = response.json()
            except TimeoutError:
                signal = "timeout"
            except httpx2.RequestError:
                signal = "connect"
            elapsed = round((time.perf_counter() - start) * 1000, 1)
            valid = bool(payload and (payload.get("mode") == "transit" and len(payload.get("stops", ())) >= 2
                                     if self.route_switch else payload.get("source") == index))
            return {"name": self.sources[index], "latency_ms": elapsed, "valid": valid,
                    "signal": signal or (None if valid else "unavailable"),
                    "route_scores": payload.get("route_scores", {}) if valid else {}}

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond),
                                      base_url="http://festival-trial.invalid", trust_env=False) as client:
            if self.route_switch:
                primary = await measure(client, 0)
                readings = [primary]
                if action == "fallback_provider_switch":
                    readings.append(await measure(client, 1))
                valid = readings[-1]["valid"]
            else:
                # The failed provider is probed for evidence; its result is excluded from comparison.
                readings = await asyncio.gather(*(measure(client, i) for i in range(3)))
                sources = [item["route_scores"] for item in readings if item["valid"]]
                comparable = set.intersection(*(set(scores) for scores in sources)) if sources else set()
                ranked = sorted(comparable, key=lambda route: (sum(scores[route] for scores in sources), route))
                valid = bool(ranked) and len(sources) >= (2 if action == "safe_degrade" else 3)
        return {"providers": [{key: value for key, value in source.items() if key != "route_scores"}
                              for source in readings],
                "comparison": ranked if not self.route_switch and valid else [], "valid": valid, "signal": readings[0]["signal"],
                "calls": len(readings), "fallback": False,
                "latency_ms": round(sum(item["latency_ms"] for item in readings) if self.route_switch
                                    else max(item["latency_ms"] for item in readings), 1)}
