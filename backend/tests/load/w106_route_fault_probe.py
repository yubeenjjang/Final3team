"""W106 귀가 경로 부하·장애 재현 도구 (최소판).

정상 → 장애 주입 → 주입 종료 순서로 귀가 경로 API에 일정한 속도의 부하를 걸고,
요청마다 원시 기록을 남긴 뒤 10초 창 지표(`route_query_metrics` 칸 이름)와
30초 영향(`impact_30s`, Diagnosis 입력 형식)으로 묶는다.

- 실제 경로 API 코드(접수·중복 병합·캐시·한도)를 프로세스 안에서 띄우고, 공급원만 시험용으로 바꾼다.
  외부 API(TMAP·카카오)는 부르지 않는다. 방식은 W96 측정기(`tests/w96_internal_probe.py`)를 따른다.
- 장애 종류: `upstream_delay`(시험용 공급원 응답 지연), `internal_delay`(서버 안쪽 단계 지연),
  `internal_contention`(R2 대기열 조정이 감싸는 내부 처리 구간 `_resolve_query`에서, 들어온 순간의 동시 처리 수가
  용량을 넘는 만큼 느려지는 공유 자원. 지연 = 기본 지연 × max(1, 동시 처리 수 ÷ 용량). W51 R2 효과 비교용, 12/16 유빈님 확인).
  `internal_delay`는 접수·결과 조회 단계(`_control_snapshot`)에 걸려 R2 밖이라 R2 효과 비교에 쓰지 않는다.
- 지표는 **측정기가 본 관측값**이다. 서버가 DB에 남기는 10초 지표(W49)가 생기면 그것이 정식 근거이고,
  이 결과는 그 값과 대조하는 용도로 쓴다.

실행 (backend 폴더에서):
  python -m tests.load.w106_route_fault_probe --fault upstream_delay --output /tmp/w106.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import string
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi.testclient import TestClient

from api.main import app
from api.repositories.route_store import RouteStore
from api.services import real_routes, route_rate_limit
from tests.w96_internal_probe import LocalProvider, LocalQuota

COMPLETION_LIMIT_S = 10.0  # POLICY-v1 3절: 제출부터 10초 안에 검증된 경로를 받은 경우만 유효 완료
PHASES = ("baseline", "fault", "after_action")  # B0에서 after_action은 "조치 없이 주입을 끈 뒤 관찰"
COUNTS = ("offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors")


class FaultState:
    """지금 단계에서 넣을 지연(초)과 그 지연을 받을 호출 비율. 부하 실행기가 단계마다 바꾼다."""

    def __init__(self, ratio: float = 1.0, seed: int = 0) -> None:
        self.upstream_s = 0.0
        self.internal_s = 0.0
        self.contention_s = 0.0  # internal_contention의 기본 지연. 0이면 경합 없음
        self.ratio, self._rng, self._lock = ratio, random.Random(seed), Lock()

    def hit(self) -> bool:
        """이번 호출에 지연을 넣을지. ratio=1이면 항상, 그 밖은 seed로 재현되는 추첨."""
        if self.ratio >= 1:
            return True
        with self._lock:
            return self._rng.random() < self.ratio


class TimedProvider(LocalProvider):
    """W96 시험용 공급원에 '지금 지연'과 호출 시각 기록을 더한 것."""

    def __init__(self, name: str, base_delay_s: float, fault: FaultState, clock) -> None:
        super().__init__(name, base_delay_s)
        self.base_s, self.fault, self.clock, self.calls_log, self.log_lock = base_delay_s, fault, clock, [], Lock()

    def query(self, query):
        started = self.clock()
        self.delay_s = self.base_s + (self.fault.upstream_s if self.fault.upstream_s and self.fault.hit() else 0.0)
        result = super().query(query)
        with self.log_lock:
            self.calls_log.append({"t": started, "ms": (self.clock() - started) * 1000,
                                   "destination": _dest_key(*query.destination)})
        return result


def _dest_key(a: float, b: float) -> str:
    """목적지 비교용 키. 공급원은 (위도, 경도) 튜플을 받으므로 순서와 상관없이 맞춘다."""
    low, high = sorted((round(a, 6), round(b, 6)))
    return f"{low}:{high}"


def _p(values: list[float], q: float) -> float | None:
    if not values:
        return None
    return round(sorted(values)[math.ceil(len(values) * q) - 1], 2)


def _simulation_id(rng: random.Random) -> str:
    return "sim_" + "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(20))


def _one(client: TestClient, clock, destination: dict, festival_id: str, inflight: dict) -> dict:
    with inflight["lock"]:
        inflight["now"] += 1
        inflight["peak"] = max(inflight["peak"], inflight["now"])
        now_inflight = inflight["now"]
    started = clock()
    row = {"t": started, "destination": _dest_key(destination["lat"], destination["lng"]), "inflight": now_inflight}
    try:
        response = client.post("/api/v1/routes/return", json={
            "request_id": uuid4().hex, "festival_id": festival_id, "destination": destination})
        row["http_status"] = response.status_code
        payload = response.json()
        status, token, status_url = payload.get("route_status"), None, None
        # 접수는 202, 결과 조회는 처리 중이어도 200을 준다. 둘 다 "아직 처리 중"이므로 계속 조회한다
        while response.status_code in (200, 202) and status in {"queued", "processing"}:
            if clock() - started >= COMPLETION_LIMIT_S:
                break
            # 토큰은 접수 응답에만 있을 수 있어 처음 받은 값을 계속 쓴다
            token = token or payload.get("route_access_token") or response.headers.get("X-Route-Access-Token")
            if not token:
                row["error"] = "MISSING_ROUTE_TOKEN"
                break
            time.sleep(0.05)
            status_url = status_url or payload.get("status_url") or f"/api/v1/routes/return/{payload['route_request_id']}"
            response = client.get(status_url, headers={"X-Route-Access-Token": token})
            payload = response.json()
            status = payload.get("route_status")
        row["route_status"] = status
        row["error"] = row.get("error") or (payload.get("error") or {}).get("code")
        row["valid_route"] = payload.get("completed_valid_route") is True and status == "ready"
    except Exception as error:  # 측정기는 멈추지 않고 오류로 센다
        row.update(http_status=None, route_status=None, valid_route=False, error=type(error).__name__)
    finally:
        row["completion_ms"] = round((clock() - started) * 1000, 2)
        with inflight["lock"]:
            inflight["now"] -= 1
    return row


def _classify(row: dict) -> str:
    if row["http_status"] in (429, 503):
        return "rejection"
    if row["valid_route"] and row["completion_ms"] <= COMPLETION_LIMIT_S * 1000:
        return "valid"
    if row["route_status"] in ("queued", "processing") or row["completion_ms"] > COMPLETION_LIMIT_S * 1000:
        return "timeout"
    return "error"


def _windows(rows, calls, phase_at, window_s, t0_wall, sim_id) -> list[dict]:
    """요청 제출 시각 기준으로 10초 창에 묶는다. 마지막 미완성 창은 버린다."""
    out = []
    up_by_dest = {call["destination"]: call["ms"] for call in calls}
    for phase, (start, end) in phase_at.items():
        for index in range(int((end - start) // window_s)):
            lo, hi = start + index * window_s, start + (index + 1) * window_s
            batch = [row for row in rows if lo <= row["t"] < hi]
            kinds = [_classify(row) for row in batch]
            ups = [call for call in calls if lo <= call["t"] < hi]
            internal = [max(0.0, row["completion_ms"] - up_by_dest.get(row["destination"], 0.0))
                        for row, kind in zip(batch, kinds) if kind == "valid"]
            done = [row["completion_ms"] for row, kind in zip(batch, kinds) if kind == "valid"]
            out.append({
                "metric_id": f"w106:{sim_id}:{phase}:{index}", "simulation_id": sim_id, "phase": phase,
                "window_at": (t0_wall + timedelta(seconds=lo)).isoformat(),
                "offered_requests": len(batch),
                "accepted_count": sum(kind != "rejection" for kind in kinds),
                "valid_completed_count": kinds.count("valid"),
                "rejections": kinds.count("rejection"), "timeouts": kinds.count("timeout"),
                "errors": kinds.count("error"),
                "unique_route_keys": len({row["destination"] for row in batch}),
                "backend_execution_count": len(ups),
                "p50_ms": _p(done, 0.5), "p95_ms": _p(done, 0.95),
                "upstream_p95_ms": _p([call["ms"] for call in ups], 0.95),
                "internal_p95_ms": _p(internal, 0.95),
                "inflight_max_client": max((row["inflight"] for row in batch), default=0),
                "is_mock": True,
            })
    return out


def impact_30s(windows: list[dict], window_s: float) -> dict | None:
    """Diagnosis 입력(`impact_30s`) 형식. 연속 3개 창이 다 있어야 complete=True."""
    if len(windows) < 3:
        return None
    rows = windows[:3]
    counts = {name: sum(row[name] for row in rows) for name in COUNTS}
    offered = counts["offered_requests"]
    if offered == 0:
        return None
    unique = sum(row["unique_route_keys"] for row in rows)
    return {
        "from": rows[0]["window_at"],
        "to": (datetime.fromisoformat(rows[0]["window_at"]) + timedelta(seconds=3 * window_s)).isoformat(),
        "complete": True, "metric_ids": [row["metric_id"] for row in rows], **counts,
        "valid_completed_rate": counts["valid_completed_count"] / offered,
        "error_rate": (counts["rejections"] + counts["timeouts"] + counts["errors"]) / offered,
        "duplicate_ratio_lower_bound": 1 - unique / offered,
        "duplicate_ratio_rule": "1 - sum(unique_route_keys)/sum(offered_requests)",
    }


FAULTS = ("upstream_delay", "internal_delay", "internal_contention")


def run(*, fault: str, scenario: str = "unique_keys", rps: float = 4.0, phase_s: float = 30.0,
        window_s: float = 10.0, base_delay_s: float = 0.05, fault_delay_s: float = 2.0,
        seed: int = 4801, festival_id: str = "fst_000001", fault_ratio: float = 1.0,
        store: str = "memory", server_wait_s: float = 0.0, contention_capacity: int = 4,
        phase_lengths: dict[str, float] | None = None) -> dict:
    """store="db"면 경로 요청을 DB에 저장한다(서버 internal 지연이 그 구간을 잰다).
    server_wait_s>0이면 시작을 시계 10초 경계에 맞추고, 끝난 뒤 W49 집계자가 창을 저장할 때까지 기다린다."""
    if fault not in FAULTS:
        raise ValueError(f"장애 종류는 {', '.join(FAULTS)} 중 하나입니다")
    lengths = {phase: float((phase_lengths or {}).get(phase) or phase_s) for phase in PHASES}
    if not 1 <= contention_capacity <= 64 or any(length < 3 * window_s for length in lengths.values()):
        raise ValueError("경합 용량 1~64, 단계마다 창 3개 이상의 길이가 필요합니다")
    if scenario not in ("unique_keys", "duplicate_keys"):
        raise ValueError("시나리오는 unique_keys 또는 duplicate_keys입니다")
    if not (0 < rps <= 50 and window_s > 0 and phase_s >= 3 * window_s and 0 <= base_delay_s <= 1
            and 0 < fault_delay_s <= 15 and 0 < fault_ratio <= 1):
        raise ValueError("rps 0~50, 단계 길이 ≥ 창 3개, 기본 지연 0~1초, 장애 지연 0~15초, 장애 비율 0~1이 필요합니다")
    rng = random.Random(seed)  # 목적지 배정만 seed로 재현한다. 부하 시험 ID는 실행마다 새로 만든다
    sim_id = _simulation_id(random.Random())
    clock, state = time.monotonic, FaultState(fault_ratio, seed)
    if store not in ("memory", "db") or not 0 <= server_wait_s <= 120:
        raise ValueError("저장소는 memory 또는 db, 서버 대기는 0~120초입니다")
    # UTIC_ENABLED: api.main이 저장소 .env를 읽어 켜 두면, 앱 시작 때 UTIC 갱신 작업이 실제 외부 API를 부른다.
    names = ("ROUTE_PROVIDER", "ROUTE_STORE", "ROUTE_RATE_LIMIT_PER_MIN", "FESTIVAL_DATA", "UTIC_ENABLED")
    saved_env = {name: os.environ.get(name) for name in names}
    saved_service, saved_limit = real_routes.get_service, route_rate_limit.state
    rows, inflight = [], {"now": 0, "peak": 0, "lock": Lock()}
    try:
        os.environ.update(ROUTE_PROVIDER="real", ROUTE_STORE=store, ROUTE_RATE_LIMIT_PER_MIN="100000",
                          FESTIVAL_DATA="mock", UTIC_ENABLED="false")
        route_rate_limit.state = route_rate_limit.MemoryAuthState()
        primary = TimedProvider("tmap", base_delay_s, state, clock)
        secondary = TimedProvider("kakao", base_delay_s, state, clock)
        service = real_routes.RealRouteService(tmap=lambda: primary, kakao=lambda: secondary, quota=LocalQuota(),
                                               store=RouteStore() if store == "db" else None)
        original_snapshot = service._control_snapshot

        def slow_snapshot(festival):  # 서버 안쪽 단계(통제 정보 조회)에 지연을 넣는다
            if state.internal_s and state.hit():
                time.sleep(state.internal_s)
            return original_snapshot(festival)

        service._control_snapshot = slow_snapshot
        original_resolve, contention = service._resolve_query, {"active": 0, "peak": 0}

        async def contended_resolve(record):  # R2 관문 안쪽: 동시 처리 수가 용량을 넘을수록 느려진다
            if not state.contention_s:
                return await original_resolve(record)
            contention["active"] += 1  # 이벤트 루프 하나에서만 바뀌므로 잠금이 필요 없다
            contention["peak"] = max(contention["peak"], contention["active"])
            try:
                await asyncio.sleep(state.contention_s * max(1.0, contention["active"] / contention_capacity))
            finally:
                contention["active"] -= 1
            return await original_resolve(record)

        service._resolve_query = contended_resolve
        real_routes.get_service = lambda: service
        pool = [f"{126.9 + index * 0.002:.6f}" for index in range(3)] if scenario == "duplicate_keys" else None
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=256) as executor:
            if server_wait_s:  # 서버 창(시계 10초 단위)과 측정기 창을 맞춘다
                time.sleep(10 - time.time() % 10 + 0.1)  # 경계에서 0.1초 뒤: 요청이 창 경계에 걸리지 않게
            t0, t0_wall, futures, phase_at, sent = clock(), datetime.now(timezone.utc), [], {}, 0
            elapsed = lambda: clock() - t0  # noqa: E731
            for phase in PHASES:
                injected = fault_delay_s if phase == "fault" else 0.0
                state.upstream_s = injected if fault == "upstream_delay" else 0.0
                state.internal_s = injected if fault == "internal_delay" else 0.0
                state.contention_s = injected if fault == "internal_contention" else 0.0
                start, length = elapsed(), lengths[phase]
                phase_at[phase] = (start, start + length)
                for index in range(int(length * rps)):  # 열린 부하: 응답을 기다리지 않고 일정 간격으로 보낸다
                    wait = start + index / rps - elapsed()
                    if wait > 0:
                        time.sleep(wait)
                    lng = float(rng.choice(pool)) if pool else 126.9 + sent * 0.0001
                    futures.append(executor.submit(_one, client, elapsed, {"lat": 37.5, "lng": round(lng, 6)},
                                                   festival_id, inflight))
                    sent += 1
                if (rest := start + length - elapsed()) > 0:
                    time.sleep(rest)
            state.upstream_s = state.internal_s = state.contention_s = 0.0
            rows = [future.result() for future in futures]
            if server_wait_s:  # 집계자는 창 끝 + 10초 + 5초가 지나야 저장한다
                time.sleep(server_wait_s)
    finally:
        real_routes.get_service, route_rate_limit.state = saved_service, saved_limit
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    calls = [{**call, "t": call["t"] - t0} for call in primary.calls_log + secondary.calls_log]
    windows = _windows(rows, calls, phase_at, window_s, t0_wall, sim_id)
    by_phase = {phase: [w for w in windows if w["phase"] == phase] for phase in PHASES}
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        commit = "unknown"
    return {
        "manifest": {
            "tool": "w106_route_fault_probe", "simulation_id": sim_id, "comparison_arm": "B0",
            "scenario": scenario, "seed": seed, "offered_rps": rps, "phase_s": phase_s, "phase_lengths_s": lengths,
            "window_s": window_s,
            "phases": list(PHASES), "fault": {"type": fault, "delay_s": fault_delay_s, "ratio": fault_ratio, "phase": "fault",
                                "ratio_unit": "공급원 호출 또는 통제 정보 조회 1회",
                                **({"contention_capacity": contention_capacity,
                                    "contention_peak": contention["peak"],
                                    "model": "지연 = delay_s × max(1, 진입 시 동시 처리 수 ÷ 용량), _resolve_query 앞"}
                                   if fault == "internal_contention" else {})},
            "base_provider_delay_s": base_delay_s, "completion_limit_s": COMPLETION_LIMIT_S,
            "cache_state": "cold", "route_store": store, "upstream": "mock_adapter", "code_version": commit,
            "festival_id": festival_id, "started_at": t0_wall.isoformat(),
            "client_inflight_peak": inflight["peak"],
            "server_settings": {  # 측정기 동시 요청 수(client_inflight_peak)와 따로 본다
                "route_rate_limit_per_min": 100000, "route_rate_limit_default": 10,
                "sync_wait_s": real_routes._SYNC_WAIT_S, "request_limit_s": real_routes._REQUEST_LIMIT_S,
                "flight_limit_s": real_routes._FLIGHT_LIMIT_S,
                "route_concurrency_limit": "명시 설정 없음(경로 서비스에 동시 처리 제한 코드 없음)",
                "worker_threads": f"asyncio 기본 실행기 min(32, CPU+4) = {min(32, (os.cpu_count() or 1) + 4)}",
                "queue_depth": "미확인(서버만 알 수 있음)",
            },
            "limitations": ("측정기 관측값이며 서버 DB 지표(route_query_metrics)가 아님. internal_p95_ms는 "
                            "완료 시간에서 같은 목적지의 공급원 호출 시간을 뺀 추정치. internal_delay는 서버의 통제 정보 조회 "
                            "단계 1회마다 들어가며, 접수와 결과 조회에서 각각 거치므로 지연이 주입값보다 크게 보일 수 "
                            "있음. queue_depth는 서버만 알 수 "
                            "있어 비움. 외부 API·DB 저장 미포함"),
        },
        "windows": windows,
        "impact_30s": {phase: impact_30s(by_phase[phase], window_s) for phase in PHASES},
        "requests": [{**row, "t": round(row["t"], 3)} for row in rows],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fault", choices=FAULTS, required=True)
    parser.add_argument("--scenario", choices=("unique_keys", "duplicate_keys"), default="unique_keys")
    parser.add_argument("--rps", type=float, default=4.0)
    parser.add_argument("--phase-s", type=float, default=30.0)
    parser.add_argument("--fault-delay-s", type=float, default=2.0)
    parser.add_argument("--contention-capacity", type=int, default=4, help="internal_contention 공유 자원 용량")
    for phase in PHASES:
        parser.add_argument(f"--{phase.replace('_', '-')}-s", type=float, default=None,
                            help=f"{phase} 단계 길이(초). 없으면 --phase-s")
    parser.add_argument("--store", choices=("memory", "db"), default="memory")
    parser.add_argument("--server-wait-s", type=float, default=0.0,
                        help="W49 서버 지표와 대조할 때: 10초 경계 맞춤 + 끝난 뒤 대기(초, 예: 30)")
    parser.add_argument("--fault-ratio", type=float, default=1.0, help="장애 단계에서 지연을 받을 호출 비율(0~1)")
    parser.add_argument("--seed", type=int, default=4801)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(fault=args.fault, scenario=args.scenario, rps=args.rps, phase_s=args.phase_s,
                 fault_delay_s=args.fault_delay_s, seed=args.seed, fault_ratio=args.fault_ratio, store=args.store,
                 server_wait_s=args.server_wait_s, contention_capacity=args.contention_capacity,
                 phase_lengths={phase: getattr(args, f"{phase}_s") for phase in PHASES})
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for phase, impact in result["impact_30s"].items():
        if impact:
            print(f"{phase}: 요청 {impact['offered_requests']} 유효 완료율 {impact['valid_completed_rate']:.3f} "
                  f"오류율 {impact['error_rate']:.3f}")
    print(f"W106 결과 저장: {args.output} ({result['manifest']['simulation_id']})")


if __name__ == "__main__":
    main()
