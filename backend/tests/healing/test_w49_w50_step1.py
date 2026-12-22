"""W49 upstream_status 3단계 판정, W48RecoveryPolicy, R2 Redis 다중 프로세스 제어 검증."""

from __future__ import annotations

import asyncio
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import socket
import subprocess
import time
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError

from agents.a19_plan import build_a19_select_payload
from agents.healing_contract import normalize_a18_policy, propose_from_a18
from api.errors import ApiError
from api.healing import executor as healing_lab_executor, metrics
from api.healing.policy import POLICY_VERSION, W48RecoveryPolicy
from api.healing.r2_runtime import (
    ACTIVE_ACTION_KEY,
    R2DistributedGate,
    R2ToggleConflictError,
    disable_r2_toggle,
    enable_r2_toggle,
    get_active_r2_toggle,
    reconcile_r2_with_db_state,
)
from api.main import app
from api.providers.route_base import KST, ProviderResult, RouteQuery, make_candidate
from api.schemas.healing import ActiveAction
from api.schemas.routes import ReturnRouteRequest
from api.services import real_routes


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def local_redis_url() -> str:
    """루프백(127.0.0.1) 전용 일회용 Redis 컨테이너를 띄워 실제 Lua·다중 프로세스 제어를 검증한다."""
    port = _find_free_port()
    name = f"nol-test-r2-redis-{uuid4().hex[:8]}"
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:6379",
            "redis:7-alpine",
            "redis-server",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"로컬 Docker Redis를 시작할 수 없습니다: {started.stderr.strip()}")

    url = f"redis://127.0.0.1:{port}/0"

    async def _wait_ready() -> None:
        async with Redis.from_url(url, decode_responses=True) as client:
            for _ in range(30):
                try:
                    if await client.ping():
                        return
                except Exception:
                    await asyncio.sleep(0.1)
            raise RuntimeError("로컬 시험용 Redis 준비 시간 초과")

    try:
        asyncio.run(_wait_ready())
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True)


class _DummyProvider:
    def __init__(self, delay_s: float = 0.12, shared_active_key: str | None = None, redis_url: str | None = None):
        self.delay_s = delay_s
        self.shared_active_key = shared_active_key
        self.redis_url = redis_url
        self.calls = 0

    def query(self, query: RouteQuery) -> ProviderResult:
        self.calls += 1
        if self.redis_url and self.shared_active_key:
            import redis as sync_redis

            with sync_redis.Redis.from_url(self.redis_url, decode_responses=True) as client:
                current = int(client.incr(f"{self.shared_active_key}:cur"))
                while True:
                    prev_peak = int(client.get(f"{self.shared_active_key}:peak") or 0)
                    if current <= prev_peak or client.set(
                        f"{self.shared_active_key}:peak", current, xx=True
                    ) or client.set(f"{self.shared_active_key}:peak", current, nx=True):
                        break
                try:
                    time.sleep(self.delay_s)
                finally:
                    client.decr(f"{self.shared_active_key}:cur")
                    client.incr(f"{self.shared_active_key}:total")
        else:
            time.sleep(self.delay_s)

        candidate = make_candidate(
            1,
            duration_min=15,
            distance_m=1500,
            walk_m=300,
            transfers=0,
            fare_krw=1500,
            legs=[{"mode": "bus", "duration_min": 15, "path": [query.origin, query.destination]}],
            service_running=True,
            bus_crowding={"status": "unsupported", "reason": "혼잡 정보가 없어요."},
        )
        return ProviderResult("tmap", "primary", datetime.now(KST).isoformat(), [candidate], [])

    def search_place(self, query: str) -> tuple[float, float, str]:
        return 37.5, 126.9, query

    def query_car(self, query: RouteQuery) -> ProviderResult:
        return self.query(query)


class _UnlimitedQuota:
    def try_acquire(self, _provider: str) -> bool:
        return True


def _multiprocess_worker_burst(
    worker_index: int,
    redis_url: str,
    active_key: str,
    key_prefix: str,
    shared_metric_key: str,
    request_count: int,
    delay_s: float,
) -> dict[str, Any]:
    """별도 OS 프로세스에서 독립 RealRouteService를 띄워 동시에 귀가 요청을 실행한다."""
    os.environ["FESTIVAL_DATA"] = "mock"
    os.environ["ROUTE_PROVIDER"] = "real"
    os.environ["ROUTE_STORE"] = "memory"

    async def _run() -> dict[str, Any]:
        async with Redis.from_url(redis_url, decode_responses=True) as client:
            provider = _DummyProvider(
                delay_s=delay_s,
                shared_active_key=shared_metric_key,
                redis_url=redis_url,
            )
            gate = R2DistributedGate(
                client,
                active_key=active_key,
                key_prefix=key_prefix,
                poll_interval_s=0.015,
            )
            service = real_routes.RealRouteService(
                tmap=lambda: provider,
                kakao=lambda: provider,
                quota=_UnlimitedQuota(),
            )
            service._r2_gate = gate

            async def _single(idx: int) -> str:
                lng = round(126.90 + worker_index * 0.05 + idx * 0.002, 6)
                payload = {
                    "request_id": f"mp-w{worker_index}-req-{idx}-{uuid4().hex[:8]}",
                    "festival_id": "fst_000001",
                    "destination": {"lat": 37.5, "lng": lng},
                }
                req = ReturnRouteRequest.model_validate(payload)
                try:
                    status_code, body = await service.create_route("return", req, payload)
                    if status_code == 202:
                        route_id = str(body["route_request_id"])
                        token = str(body["route_access_token"])
                        for _ in range(40):
                            await asyncio.sleep(0.05)
                            polled = await service.get_route_response("return", route_id, token)
                            if polled["route_status"] not in ("queued", "processing"):
                                return f"{polled['route_status']}:{(polled.get('error') or {}).get('code')}"
                        return "poll_unfinished"
                    return f"{body.get('route_status')}:{(body.get('error') or {}).get('code')}"
                except ApiError as err:
                    return f"http_{err.status}:{err.code}"

            outcomes = await asyncio.gather(*(_single(i) for i in range(request_count)))
            return {"pid": os.getpid(), "outcomes": outcomes}

    return asyncio.run(_run())


# =====================================================================
# 1. W49 upstream_status 3단계 판정 및 queue_depth_max 집계 검증
# =====================================================================


def test_w49_upstream_status_three_states_and_insufficient_evidence_unknown():
    # 1) 레거시 창(upstream_samples 메타 없음) -> 근거 부족이므로 반드시 unknown 유지
    legacy_windows = [
        {"samples": [4200.0] * 10},
        {"samples": [4300.0] * 10},
        {"samples": [4400.0] * 10},
    ]
    state = {}
    for end in (130, 140, 150):
        state, out = metrics.detect(legacy_windows, end, 3000.0, state)
        assert out is None
    _, out = metrics.detect(legacy_windows, 160, 3000.0, state)
    assert out is not None and out.upstream_status == "unknown"

    # 2) 캐시/공유 위주로 upstream 실제 호출 표본이 20개 미만(< MIN_UPSTREAM_SAMPLES=20) -> unknown 유지
    low_upstream = [
        {"samples": [4200.0] * 10, "upstream_samples": [280.0] * 7, "upstream_errors": 0},
        {"samples": [4200.0] * 10, "upstream_samples": [310.0] * 6, "upstream_errors": 0},
        {"samples": [4200.0] * 10, "upstream_samples": [300.0] * 6, "upstream_errors": 0},
    ]
    assert sum(len(w["upstream_samples"]) for w in low_upstream) == 19
    assert metrics.classify_upstream_status(low_upstream, 3000.0) == "unknown"

    # 3) TMAP 실측(273~314ms) 및 A-2 정상 범위(400ms) 수준, 원시 표본 >= 20개 -> normal
    healthy_upstream = [
        {"samples": [4100.0] * 10, "upstream_samples": [270.0, 310.0, 390.0, 285.0, 305.0, 330.0, 360.0], "upstream_errors": 0},
        {"samples": [4200.0] * 10, "upstream_samples": [280.0, 410.0, 420.0, 290.0, 315.0, 340.0, 380.0], "upstream_errors": 0},
        {"samples": [4300.0] * 10, "upstream_samples": [295.0, 350.0, 450.0, 300.0, 325.0, 370.0], "upstream_errors": 0},
    ]
    state = {}
    for end in (130, 140, 150):
        state, _ = metrics.detect(healthy_upstream, end, 3000.0, state)
    _, detected_normal = metrics.detect(healthy_upstream, 160, 3000.0, state)
    assert detected_normal is not None
    assert detected_normal.upstream_status == "normal"

    # 4) W106 upstream_delay(2,000ms+) 지연(표본 >= 20개) -> degraded
    slow_upstream = [
        {"samples": [4500.0] * 10, "upstream_samples": [2100.0] * 7, "upstream_errors": 0},
        {"samples": [4600.0] * 10, "upstream_samples": [2050.0] * 7, "upstream_errors": 0},
        {"samples": [4700.0] * 10, "upstream_samples": [2150.0] * 6, "upstream_errors": 0},
    ]
    assert metrics.classify_upstream_status(slow_upstream, 3000.0) == "degraded"

    # 5) 지연 표본이 20개 미만(6건)이어도 공급원 예외 비율이 5건 이상 표본에서 50% 이상이면 명확한 공급원 장애 -> degraded
    error_upstream = [
        {"samples": [4200.0] * 10, "upstream_samples": [120.0, 130.0], "upstream_errors": 1},
        {"samples": [4200.0] * 10, "upstream_samples": [110.0, 140.0], "upstream_errors": 1},
        {"samples": [4200.0] * 10, "upstream_samples": [125.0, 135.0], "upstream_errors": 2},
    ]
    assert metrics.classify_upstream_status(error_upstream, 3000.0) == "degraded"

    # 6) 정상 상한(1,000ms) 초과 ~ 저하 하한(1,500ms) 이하의 모호 구간 -> 추정 금지, unknown 유지
    ambiguous_upstream = [
        {"samples": [4200.0] * 10, "upstream_samples": [1200.0] * 7, "upstream_errors": 0},
        {"samples": [4200.0] * 10, "upstream_samples": [1250.0] * 7, "upstream_errors": 0},
        {"samples": [4200.0] * 10, "upstream_samples": [1300.0] * 6, "upstream_errors": 0},
    ]
    assert metrics.classify_upstream_status(ambiguous_upstream, 3000.0) == "unknown"


def test_w49_aggregate_tracks_upstream_samples_errors_queue_depth_and_r2_rejections():
    start = 200
    events = {
        "observed": True,
        "r0:offer:1": {"at": start},
        "r0:queue:2": {"depth": 3},
        "r0:start:3": {"at": start + 0.05},
        "r0:execution:4": {},
        "r0:upstream:5": {"ms": 275.0, "ok": True},
        "r0:finish:6": {
            "at": start + 0.4,
            "ms": 350.0,
            "valid": True,
            "key": "v2:r0",
            "status": "ready",
        },
        "r0:response:7": {"status": 200, "ms": 355.0, "rejected": False},
        # R2 ROUTE_OVERLOADED 503 거절(rejected=True) -> errors가 아닌 rejections로 분류
        "r1:offer:1": {"at": start},
        "r1:queue:2": {"depth": 12},
        "r1:result:3": {"status": "rejected", "valid": False, "ms": 4.0},
        "r1:response:4": {"status": 503, "ms": 5.0, "rejected": True},
        # 공급원 호출 실패 기록(ok=False) + 일반 503(rejected=False) -> errors로 분류
        "r2:offer:1": {"at": start},
        "r2:execution:2": {},
        "r2:upstream:3": {"ms": 95.0, "ok": False},
        "r2:response:4": {"status": 503, "ms": 100.0, "rejected": False},
    }
    window = metrics.aggregate(start, events, [])
    assert window is not None
    assert window.metric.queue_depth_max == 12
    assert window.metric.rejections == 1
    assert window.metric.errors == 1
    assert window.metric.valid_completed_count == 1
    assert window.upstream_samples == [275.0, 95.0]
    assert window.upstream_errors == 1


# =====================================================================
# 2. W48RecoveryPolicy R2 허용·차단 및 Agent 계약(A18/A19) 호환성 검증
# =====================================================================


def _sample_incident(
    *,
    injected_test: bool = False,
    failure_domain: str = "internal_route",
    upstream_status: str = "normal",
    p95_ms: float = 4350.0,
    sample_count: int = 45,
    sustained_s: int = 30,
    sample_status: str = "valid",
    duplicate_ratio: float | None = None,
) -> dict[str, Any]:
    metrics_before: dict[str, Any] = {"p95_ms": p95_ms}
    if duplicate_ratio is not None:
        metrics_before["duplicate_ratio"] = duplicate_ratio
    return {
        "incident_id": "inc_01JSTEP1TEST01",
        "failure_domain": failure_domain,
        "injected_test": injected_test,
        "detection_rule": "a04_p95_gt_3000ms_for_30s",
        "before_metrics": {
            "detection": {
                "from": "2026-12-15T06:00:00+00:00",
                "to": "2026-12-15T06:00:30+00:00",
                "sample_count": sample_count,
                "p95_ms": p95_ms,
                "threshold_exceeded_for_s": sustained_s,
                "sample_status": sample_status,
                "upstream_status": upstream_status,
                "evidence_refs": ["rqm_101", "rqm_102", "rqm_103"],
            },
            "metrics_before": metrics_before,
        },
    }


def test_w48_recovery_policy_allows_r2_on_live_and_unique_test_and_integrates_with_agent_contracts():
    policy = W48RecoveryPolicy(max_concurrency=4, queue_max=50)
    now = datetime(2026, 12, 15, 6, 1, tzinfo=timezone.utc)

    # 1) 실서비스(live) 사건(simulation=None) 허용
    live_evaluated = policy.evaluate(
        _sample_incident(injected_test=False),
        None,
        active=[],
        attempts_used=0,
        evaluated_at=now,
    )
    assert live_evaluated.policy_version == POLICY_VERSION
    assert [item.action for item in live_evaluated.allowed] == ["bounded_queue_adjust"]
    assert live_evaluated.allowed[0].limits == {
        "max_minutes": 6,
        "max_concurrency": 4,
        "queue_max": 50,
    }
    assert live_evaluated.allowed[0].preconditions == {"upstream_p95_normal": True}

    # 2) 모의 시험(injected_test=True, scenario=unique_keys) 허용 + Dayoung A18/A19 어댑터 완전 호환 확인
    sim_evaluated = policy.evaluate(
        _sample_incident(injected_test=True),
        {"scenario": "unique_keys"},
        active=[],
        attempts_used=1,
        evaluated_at=now,
    )
    a18_json = sim_evaluated.model_dump(mode="json")
    normalized = normalize_a18_policy(a18_json, incident_id="inc_01JSTEP1TEST01")
    assert normalized["allowed"] == ["bounded_queue_adjust"]
    assert normalized["remaining_attempts"] == 2

    diagnosis = {
        "incident_id": "inc_01JSTEP1TEST01",
        "decision": "diagnosed",
        "cause": "capacity",
        "reason": "내부 대기열 지연 급증, 외부 공급원 지연 정상",
        "facts": {"queue_depth": 14, "upstream_status": "normal"},
        "evidence_refs": ["rqm_103"],
    }
    proposal = propose_from_a18(
        diagnosis,
        a18_json,
        lambda ctx: {
            "decision": "select",
            "action": "bounded_queue_adjust",
            "reason": "공급원이 정상이므로 내부 동시성과 대기열 상한을 제어합니다.",
            "evidence_refs": ctx["evidence_refs"],
        },
    )
    assert proposal["decision"] == "select" and proposal["action"] == "bounded_queue_adjust"
    a19_body = build_a19_select_payload(diagnosis, a18_json, proposal)
    assert a19_body["action"] == "bounded_queue_adjust"
    assert a19_body["evidence_refs"] == ["rqm_103"]


@pytest.mark.parametrize(
    ("incident_kwargs", "simulation", "expected_fragment"),
    [
        ({"upstream_status": "unknown"}, None, "upstream_status=unknown"),
        ({"upstream_status": "degraded"}, None, "외부 길찾기 공급원 지연·오류"),
        ({"failure_domain": "route_upstream"}, None, "failure_domain=route_upstream"),
        ({"sample_count": 29}, None, "표본 30개"),
        ({"sustained_s": 20}, None, "30초 지속"),
        ({"p95_ms": 3000.0}, None, "임계값(3000ms)을 초과하지 않음"),
        ({"injected_test": True}, {"scenario": "duplicate_keys"}, "반복 부하(A-1)"),
        ({"duplicate_ratio": 0.65}, None, "중복 요청 비율"),
    ],
)
def test_w48_recovery_policy_blocks_r2_when_preconditions_unmet(
    incident_kwargs: dict[str, Any],
    simulation: dict[str, Any] | None,
    expected_fragment: str,
):
    policy = W48RecoveryPolicy()
    now = datetime(2026, 12, 15, 6, 1, tzinfo=timezone.utc)
    evaluated = policy.evaluate(
        _sample_incident(**incident_kwargs),
        simulation,
        active=[],
        attempts_used=0,
        evaluated_at=now,
    )
    assert evaluated.allowed == []
    denied_map = {item.action: item.reason for item in evaluated.not_allowed}
    assert "bounded_queue_adjust" in denied_map
    assert expected_fragment in denied_map["bounded_queue_adjust"]
    # A18 정규화 시에도 오류 없이 허용 목록이 비어 있어야 함
    normalized = normalize_a18_policy(
        evaluated.model_dump(mode="json"),
        incident_id="inc_01JSTEP1TEST01",
    )
    assert normalized["allowed"] == []


def test_w48_recovery_policy_reports_zero_remaining_budget_when_active_or_exhausted():
    policy = W48RecoveryPolicy()
    now = datetime(2026, 12, 15, 6, 1, tzinfo=timezone.utc)
    active_item = ActiveAction(
        action="bounded_queue_adjust",
        attempt_id="ra_01JACTIVE0001",
        enabled_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=4),
    )
    with_active = policy.evaluate(
        _sample_incident(),
        None,
        active=[active_item],
        attempts_used=1,
        evaluated_at=now,
    )
    norm_active = normalize_a18_policy(with_active.model_dump(mode="json"), incident_id="inc_01JSTEP1TEST01")
    assert norm_active["remaining_attempts"] == 0

    exhausted = policy.evaluate(
        _sample_incident(),
        None,
        active=[],
        attempts_used=3,
        evaluated_at=now,
    )
    norm_exhausted = normalize_a18_policy(exhausted.model_dump(mode="json"), incident_id="inc_01JSTEP1TEST01")
    assert norm_exhausted["remaining_attempts"] == 0


# =====================================================================
# 3. R2 런타임 토글 생명주기·중복 방지·만료·장애 안전성·정합성 복구 검증
# =====================================================================


def test_r2_toggle_idempotency_conflict_expiry_and_reconciliation(local_redis_url: str):
    active_key = f"{ACTIVE_ACTION_KEY}:unit:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:unit:{uuid4().hex[:8]}"

    async def _run() -> None:
        async with Redis.from_url(local_redis_url, decode_responses=True) as redis:
            t0 = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)

            # 1) 최초 활성화
            first = await enable_r2_toggle(
                redis,
                attempt_id="ra_01JATTEMPT001",
                incident_id="inc_01JINC001",
                max_concurrency=3,
                queue_max=20,
                queue_timeout_s=1.5,
                max_minutes=5,
                now=t0,
                active_key=active_key,
            )
            assert first.applied is True and first.already_active is False
            ttl = await redis.ttl(active_key)
            assert 350 <= ttl <= 360  # max_minutes(300s) + 60s safety TTL

            # 2) 동일 attempt_id 재호출 -> 중복 적용 방지(원래 enabled_at 유지)
            replay = await enable_r2_toggle(
                redis,
                attempt_id="ra_01JATTEMPT001",
                incident_id="inc_01JINC001",
                max_concurrency=3,
                queue_max=20,
                now=t0 + timedelta(seconds=15),
                active_key=active_key,
            )
            assert replay.applied is False and replay.already_active is True
            assert replay.state.enabled_at == first.state.enabled_at

            # 3) 다른 attempt_id 활성화 시도 -> 충돌 차단
            with pytest.raises(R2ToggleConflictError) as conflict:
                await enable_r2_toggle(
                    redis,
                    attempt_id="ra_01JATTEMPT002",
                    incident_id="inc_01JINC001",
                    now=t0 + timedelta(seconds=20),
                    active_key=active_key,
                )
            assert conflict.value.active_attempt_id == "ra_01JATTEMPT001"

            # 4) 만료 시각 경과 시 safety TTL이 남아 있어도 비활성(None) 판정 & 새 attempt 허용
            expired_view = await get_active_r2_toggle(
                redis,
                now=t0 + timedelta(minutes=5, seconds=1),
                active_key=active_key,
            )
            assert expired_view is None

            second = await enable_r2_toggle(
                redis,
                attempt_id="ra_01JATTEMPT002",
                incident_id="inc_01JINC001",
                now=t0 + timedelta(minutes=5, seconds=1),
                active_key=active_key,
            )
            assert second.applied is True

            # 5) 다른 attempt_id로 해제 요청 -> 보호(attempt_mismatch)
            mismatch = await disable_r2_toggle(
                redis,
                attempt_id="ra_01JATTEMPT001",
                active_key=active_key,
                key_prefix=key_prefix,
            )
            assert mismatch.disabled is False and mismatch.reason == "attempt_mismatch"

            # 6) Case A 재시작 복구: 토글 적용 직후 Worker 종료(DB는 claimed 상태, attempt 행 미생성)
            adopted = await reconcile_r2_with_db_state(
                redis,
                db_active_attempt=None,
                claimed_reservation={
                    "attempt_id": "ra_01JATTEMPT002",
                    "action": "bounded_queue_adjust",
                    "status": "claimed",
                },
                now=t0 + timedelta(minutes=6),
                active_key=active_key,
                key_prefix=key_prefix,
            )
            assert adopted.outcome == "adopted_existing_toggle"
            assert adopted.state is not None and adopted.state.attempt_id == "ra_01JATTEMPT002"

            # 7) Case B 고아 토글 정리: DB에 활성 시도가 없으면 Redis 토글 해제
            cleaned = await reconcile_r2_with_db_state(
                redis,
                db_active_attempt=None,
                claimed_reservation=None,
                now=t0 + timedelta(minutes=6),
                active_key=active_key,
                key_prefix=key_prefix,
            )
            assert cleaned.outcome == "disabled_orphan_toggle"
            assert await get_active_r2_toggle(redis, now=t0 + timedelta(minutes=6), active_key=active_key) is None

            # 8) Case C Redis 유실 복원: DB에는 미만료 활성 시도가 있는데 Redis 키가 비어 있으면 남은 시간만큼 복원
            restored = await reconcile_r2_with_db_state(
                redis,
                db_active_attempt={
                    "attempt_id": "ra_01JATTEMPT003",
                    "incident_id": "inc_01JINC003",
                    "action": "bounded_queue_adjust",
                    "action_enabled_at": t0 + timedelta(minutes=5),
                    "action_disabled_at": None,
                    "stop_condition": {"max_minutes": 5},
                },
                max_concurrency=4,
                queue_max=40,
                now=t0 + timedelta(minutes=7),
                active_key=active_key,
                key_prefix=key_prefix,
            )
            assert restored.outcome == "restored_missing_toggle"
            assert restored.state is not None
            assert restored.state.expires_at == t0 + timedelta(minutes=10)
            await disable_r2_toggle(redis, active_key=active_key, key_prefix=key_prefix)

    asyncio.run(_run())


def test_r2_inactive_and_redis_failure_preserve_baseline_return_route_behavior():
    class _BrokenRedis:
        async def eval(self, *_args, **_kwargs):
            raise RedisError("simulated connection drop")

    provider = _DummyProvider(delay_s=0.01)
    broken_gate = R2DistributedGate(_BrokenRedis())  # type: ignore[arg-type]
    service = real_routes.RealRouteService(
        tmap=lambda: provider,
        kakao=lambda: provider,
        quota=_UnlimitedQuota(),
    )
    service._r2_gate = broken_gate

    async def _run() -> None:
        os.environ["FESTIVAL_DATA"] = "mock"
        payload = {
            "request_id": "r2-failopen-check-01",
            "festival_id": "fst_000001",
            "destination": {"lat": 37.5, "lng": 126.91},
        }
        req = ReturnRouteRequest.model_validate(payload)
        status, body = await service.create_route("return", req, payload)
        assert status == 200
        assert body["route_status"] == "ready"
        assert body["completed_valid_route"] is True
        assert broken_gate.redis_fail_open_count == 1

    asyncio.run(_run())


def test_r2_queue_timeout_maps_to_timed_out_route_queue_timeout(local_redis_url: str):
    active_key = f"{ACTIVE_ACTION_KEY}:qtimeout:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:qtimeout:{uuid4().hex[:8]}"

    async def _run() -> None:
        os.environ["FESTIVAL_DATA"] = "mock"
        async with Redis.from_url(local_redis_url, decode_responses=True) as redis:
            await enable_r2_toggle(
                redis,
                attempt_id="ra_01JQTIMEOUT01",
                incident_id="inc_01JQTIMEOUT01",
                max_concurrency=1,
                queue_max=2,
                queue_timeout_s=0.08,
                max_minutes=5,
                active_key=active_key,
            )
            provider = _DummyProvider(delay_s=0.35)
            gate = R2DistributedGate(
                redis,
                active_key=active_key,
                key_prefix=key_prefix,
                poll_interval_s=0.015,
            )
            service = real_routes.RealRouteService(
                tmap=lambda: provider,
                kakao=lambda: provider,
                quota=_UnlimitedQuota(),
            )
            service._r2_gate = gate

            async def _call(idx: int):
                payload = {
                    "request_id": f"r2-qtimeout-req-{idx}",
                    "festival_id": "fst_000001",
                    "destination": {"lat": 37.5, "lng": round(126.91 + idx * 0.01, 6)},
                }
                req = ReturnRouteRequest.model_validate(payload)
                try:
                    return await service.create_route("return", req, payload)
                except ApiError as err:
                    return err.status, {"error": {"code": err.code}}

            first_res, second_res = await asyncio.gather(_call(1), _call(2))
            codes = [
                (first_res[0], (first_res[1].get("error") or {}).get("code")),
                (second_res[0], (second_res[1].get("error") or {}).get("code")),
            ]
            assert (200, None) in codes
            # The route service records queue expiry as a timed-out route result.
            assert (200, "ROUTE_QUEUE_TIMEOUT") in codes
            assert any(result[1].get("route_status") == "timed_out" for result in (first_res, second_res))
            await disable_r2_toggle(redis, active_key=active_key, key_prefix=key_prefix)

    asyncio.run(_run())


# =====================================================================
# 4. 다중 API 프로세스(별도 OS 프로세스 2개) R2 동시성·대기열 제한 실증
# =====================================================================


def test_r2_enforces_global_concurrency_and_queue_across_multiple_api_processes(local_redis_url: str):
    active_key = f"{ACTIVE_ACTION_KEY}:mp:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:mp:{uuid4().hex[:8]}"
    shared_metric_key = f"test:r2:mp:obs:{uuid4().hex[:8]}"

    async def _prepare_active() -> None:
        async with Redis.from_url(local_redis_url, decode_responses=True) as redis:
            await redis.delete(
                f"{shared_metric_key}:cur",
                f"{shared_metric_key}:peak",
                f"{shared_metric_key}:total",
            )
            await enable_r2_toggle(
                redis,
                attempt_id="ra_01JMPVERIFY01",
                incident_id="inc_01JMPVERIFY01",
                max_concurrency=2,
                queue_max=2,
                queue_timeout_s=2.5,
                max_minutes=5,
                active_key=active_key,
            )

    async def _read_peak_and_disable() -> tuple[int, int]:
        async with Redis.from_url(local_redis_url, decode_responses=True) as redis:
            peak = int(await redis.get(f"{shared_metric_key}:peak") or 0)
            total = int(await redis.get(f"{shared_metric_key}:total") or 0)
            await disable_r2_toggle(redis, active_key=active_key, key_prefix=key_prefix)
            await redis.delete(
                f"{shared_metric_key}:cur",
                f"{shared_metric_key}:peak",
                f"{shared_metric_key}:total",
            )
            return peak, total

    # 1) R2 활성(max_concurrency=2, queue_max=2) 상태에서 별도 프로세스 2개가 각 4건(총 8건) 고유 요청 동시 발행
    asyncio.run(_prepare_active())
    with ProcessPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(
                _multiprocess_worker_burst,
                worker_idx,
                local_redis_url,
                active_key,
                key_prefix,
                shared_metric_key,
                4,
                0.22,
            )
            for worker_idx in range(2)
        ]
        results = [future.result(timeout=20) for future in futures]

    assert len({row["pid"] for row in results}) == 2
    all_outcomes = [item for row in results for item in row["outcomes"]]
    peak_active, total_calls = asyncio.run(_read_peak_and_disable())

    # 다중 프로세스 합산 동시 공급원 실행 수가 절대 max_concurrency(2)를 넘지 않아야 함!
    assert 1 <= peak_active <= 2
    # 총 8건 중 슬롯 2 + 대기열 2를 초과한 나머지 폭주 요청은 즉시 503 ROUTE_OVERLOADED로 보호 거절됨
    assert "http_503:ROUTE_OVERLOADED" in all_outcomes
    assert all_outcomes.count("ready:None") == total_calls
    assert total_calls >= 4

    # 2) R2 해제(비활성) 직후 동일 2개 프로세스에서 동시 6건 발행 -> 전부 ready 및 동시성 > 2 복원 확인
    with ProcessPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(
                _multiprocess_worker_burst,
                worker_idx,
                local_redis_url,
                active_key,
                key_prefix,
                shared_metric_key,
                3,
                0.20,
            )
            for worker_idx in range(2)
        ]
        unrestricted_results = [future.result(timeout=20) for future in futures]

    unrestricted_outcomes = [item for row in unrestricted_results for item in row["outcomes"]]
    peak_unrestricted, total_unrestricted = asyncio.run(_read_peak_and_disable())
    assert unrestricted_outcomes == ["ready:None"] * 6
    assert total_unrestricted == 6
    assert peak_unrestricted > 2


# =====================================================================
# 5. 기존 HEALING_LAB 시연 기능 보존 확인
# =====================================================================


def test_healing_lab_operations_demo_remains_intact(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from types import SimpleNamespace
    from api.deps import get_current_user

    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("HEALING_LAB_ENABLED", "true")
    monkeypatch.setattr(healing_lab_executor, "STORE", tmp_path)
    headers = {"x-healing-lab": "noldaga-local-healing-lab"}
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        user_id="usr_admin_test", role="admin", roles=("admin",), revocation_checked=True
    )
    final = None
    try:
        with TestClient(app) as client:
            started = client.post("/api/v1/admin/operations/runs", json={"scenario": "A2"}, headers=headers)
            assert started.status_code == 202
            run_id = started.json()["id"]
            for _ in range(40):
                detail = client.get(f"/api/v1/admin/operations/runs/{run_id}", headers=headers)
                assert detail.status_code == 200
                if detail.json()["status"] != "running":
                    break
                time.sleep(0.05)
            final = detail.json()
            assert final["status"] == "completed"
            assert final["result"]["passed"] is True
            runs = client.get("/api/v1/admin/operations/runs", headers=headers)
            assert runs.status_code == 200 and any(item["id"] == run_id for item in runs.json())
    finally:
        app.dependency_overrides.pop(get_current_user, None)
