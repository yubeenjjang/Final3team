"""Auto-Healing STEP 2 검증: STEP 1 보완 4항목 + W48 5분 재검증 + 일회용 Redis/PostgreSQL R2 실행·복구·원복·종료."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
import socket
import subprocess
import time
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from api.errors import ApiError
from api.healing import executor as healing_lab_executor
from api.healing.policy import W48RecoveryPolicy
from api.healing.r2_execution import R2RecoveryCoordinator
from api.healing.r2_runtime import (
    ACTIVE_ACTION_KEY,
    R2DistributedGate,
    disable_r2_toggle,
    enable_r2_toggle,
    get_active_r2_toggle,
    get_r2_toggle_record,
)
from api.healing.validation import evaluate_r2_validation
from api.main import app
from api.schemas.healing import DetectionInput, RecoveryPlanInput, RouteMetricInput
from api.services import healing as healing_service_module
from backend.shared.db import migrate
from shared.db import session as sessions


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def ephemeral_redis_url() -> str:
    name = f"nol-test-step2-redis-{uuid4().hex[:8]}"
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            "127.0.0.1::6379",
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
        pytest.skip(f"일회용 로컬 Redis를 시작할 수 없습니다: {started.stderr.strip()}")

    published = subprocess.run(["docker", "port", name, "6379/tcp"], capture_output=True, text=True, check=True)
    port = int(published.stdout.strip().rsplit(":", 1)[1])
    url = f"redis://127.0.0.1:{port}/0"

    async def _wait() -> None:
        async with Redis.from_url(url, decode_responses=True) as client:
            for _ in range(30):
                try:
                    if await client.ping():
                        return
                except Exception:
                    await asyncio.sleep(0.1)
            raise RuntimeError("일회용 Redis 준비 시간 초과")

    try:
        asyncio.run(_wait())
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True)


@pytest.fixture(scope="module")
def ephemeral_postgres_urls() -> dict[str, str]:
    """루프백 전용 일회용 pgvector:pg17 컨테이너를 띄우고 001~035 마이그레이션과 역할 분리를 검증·준비한다."""
    name = f"nol-test-step2-pg-{uuid4().hex[:8]}"
    admin_pw = f"adm_{uuid4().hex}"
    app_pw = f"app_{uuid4().hex}"
    svc_pw = f"svc_{uuid4().hex}"

    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_DB=noldaga",
            "-e",
            f"POSTGRES_PASSWORD={admin_pw}",
            "pgvector/pgvector:pg17",
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"일회용 로컬 PostgreSQL을 시작할 수 없습니다: {started.stderr.strip()}")

    published = subprocess.run(["docker", "port", name, "5432/tcp"], capture_output=True, text=True, check=True)
    port = int(published.stdout.strip().rsplit(":", 1)[1])
    admin_dsn = f"postgresql://postgres:{admin_pw}@127.0.0.1:{port}/noldaga"
    try:
        ready = False
        for _ in range(120):
            try:
                with psycopg.connect(admin_dsn, connect_timeout=2) as conn:
                    conn.execute("SELECT 1")
                    ready = True
                    break
            except Exception:
                time.sleep(0.5)
        if not ready:
            raise RuntimeError("일회용 PostgreSQL 준비 시간 초과")

        applied = migrate.apply_migrations(admin_dsn)
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[3]
        applied_names = {entry.removeprefix("적용: ").strip() for entry in applied}
        expected_migrations = {
            path.name
            for path in (repo_root / "Docs" / "Step 2" / "db").glob("[0-9][0-9][0-9]_*.sql")
            if not path.name.endswith("_down.sql") and path.name != "009_precheck.sql"
        }
        assert expected_migrations.issubset(applied_names), (
            f"필수 마이그레이션 미적용: missing={sorted(expected_migrations - applied_names)}"
        )

        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(f"ALTER ROLE noldaga_app WITH LOGIN PASSWORD '{app_pw}'")
            conn.execute(f"ALTER ROLE noldaga_service WITH LOGIN PASSWORD '{svc_pw}'")

        yield {
            "service_url": f"postgresql+psycopg://noldaga_service:{svc_pw}@127.0.0.1:{port}/noldaga",
            "app_url": f"postgresql+psycopg://noldaga_app:{app_pw}@127.0.0.1:{port}/noldaga",
        }
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True)


@pytest.fixture
def isolated_healing_db(monkeypatch: pytest.MonkeyPatch, ephemeral_postgres_urls: dict[str, str], use_user_db):
    engine = create_engine(ephemeral_postgres_urls["service_url"], hide_parameters=True)
    app_url = make_url(ephemeral_postgres_urls["app_url"])
    user_engine = use_user_db(app_url)
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    operator_id = uuid4()
    with engine.begin() as db:
        db.execute(
            text("INSERT INTO public.users(user_id, email, password_hash) VALUES (:uid, :email, '!')"),
            {"uid": operator_id, "email": f"{operator_id}@example.test"},
        )
        db.execute(
            text("INSERT INTO public.profiles(user_id, role) VALUES (:uid, 'operator')"),
            {"uid": operator_id},
        )
    try:
        yield engine, operator_id
    finally:
        asyncio.run(user_engine.dispose())
        engine.dispose()


def _window_metric(
    window_at: datetime,
    *,
    phase: str = "after_action",
    is_mock: bool = True,
    p95_ms: float = 1200.0,
    offered: int = 20,
    valid: int = 19,
    rejections: int = 0,
    timeouts: int = 0,
    errors: int = 0,
    queue_depth: int = 2,
) -> RouteMetricInput:
    accepted = max(valid, offered - rejections)
    return RouteMetricInput(
        phase=phase,  # type: ignore[arg-type]
        window_at=window_at,
        offered_requests=offered,
        accepted_count=accepted,
        valid_completed_count=valid,
        rejections=rejections,
        timeouts=timeouts,
        errors=errors,
        unique_route_keys=max(1, offered - 2),
        duplicate_ratio=0.1,
        backend_execution_count=accepted,
        shared_request_count=0,
        cache_hits=0,
        queue_depth_max=queue_depth,
        inflight_max=4,
        p50_ms=min(700.0, p95_ms * 0.6),
        p95_ms=p95_ms,
        internal_p95_ms=max(100.0, p95_ms - 350.0),
        upstream_p95_ms=350.0,
        is_mock=is_mock,
    )


def _create_r2_incident_and_plan(
    engine,
    operator_id,
    w48_service: healing_service_module.HealingService,
    *,
    live: bool = False,
) -> tuple[str, str, datetime]:
    """실제 PostgreSQL에 과부하 사건(baseline + fault/live)과 A19 R2 예약을 생성한다."""
    base_start = (
        datetime.now(timezone.utc).replace(second=0, microsecond=0)
        - timedelta(minutes=25)
        + timedelta(seconds=10 * (int(uuid4().int % 30)))
    )
    if live:
        # 실서비스(live) 지표 6개(직전 baseline 30s + 감지 30s)를 먼저 저장한 뒤 record_detection(metric_ids=...)
        baseline_ids = [
            healing_service_module.record_route_metric(
                _window_metric(
                    base_start - timedelta(seconds=offset),
                    phase="live",
                    is_mock=False,
                    p95_ms=1300.0,
                    offered=20,
                    valid=19,
                    rejections=0,
                    timeouts=0,
                )
            )
            for offset in (30, 20, 10)
        ]
        fault_ids = [
            healing_service_module.record_route_metric(
                _window_metric(
                    base_start + timedelta(seconds=offset),
                    phase="live",
                    is_mock=False,
                    p95_ms=4300.0,
                    offered=20,
                    valid=18,
                    rejections=1,
                    timeouts=1,
                )
            )
            for offset in (0, 10, 20)
        ]
        assert len(baseline_ids) == 3
        detection = DetectionInput(
            from_at=base_start,
            to_at=base_start + timedelta(seconds=30),
            sample_count=54,
            p95_ms=4350.0,
            threshold_exceeded_for_s=30,
            sample_status="valid",
            upstream_status="normal",
        )
        incident_id = healing_service_module.record_detection(
            detection=detection,
            metric_ids=fault_ids,
            detection_rule="a04_p95_gt_3000ms_for_30s",
            detected_at=detection.to_at,
        )
        evidence_refs = fault_ids
    else:
        sim_id = f"sim_{uuid4().hex[:20]}"
        with engine.begin() as db:
            db.execute(
                text(
                    """
                    INSERT INTO public.load_simulations
                        (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                         offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                    VALUES (:sid, :sid, 'A1', 'unique_keys', 20, 60, 600, 54, 'cold', 'step2-test', :started)
                    """
                ),
                {"sid": sim_id, "started": base_start - timedelta(minutes=2)},
            )
        detection = DetectionInput(
            from_at=base_start,
            to_at=base_start + timedelta(seconds=30),
            sample_count=54,
            p95_ms=4400.0,
            threshold_exceeded_for_s=30,
            sample_status="valid",
            upstream_status="normal",
        )
        metrics_rows = [
            *(
                _window_metric(
                    base_start - timedelta(seconds=offset),
                    phase="baseline",
                    is_mock=True,
                    p95_ms=1400.0,
                    offered=20,
                    valid=19,
                    rejections=0,
                    timeouts=0,
                )
                for offset in (30, 20, 10)
            ),
            *(
                _window_metric(
                    base_start + timedelta(seconds=offset),
                    phase="fault",
                    is_mock=True,
                    p95_ms=4400.0,
                    offered=20,
                    valid=18,
                    rejections=1,
                    timeouts=1,
                )
                for offset in (0, 10, 20)
            ),
        ]
        incident_id = healing_service_module.record_detection(
            detection=detection,
            detection_rule="a04_p95_gt_3000ms_for_30s",
            simulation_id=sim_id,
            test_mode=True,
            detected_at=detection.to_at,
            metrics=metrics_rows,
            metrics_baseline={"p95_ms": 1400.0, "valid_route_rate": 0.95, "rejections": 0, "timeouts": 0},
            metrics_before={"valid_route_rate": 0.9},
        )
        evidence_refs = healing_service_module.incident_detail(incident_id).detection["evidence_refs"]

    plan = RecoveryPlanInput(
        decision="select",
        action="bounded_queue_adjust",
        reasons=["내부 큐 포화 및 외부 공급원 정상 확인"],
        rejected_actions=[{"action": "singleflight_enable", "reason": "독립 토글 미제공"}],
        evidence_refs=evidence_refs,
    )
    receipt = w48_service.submit_plan(
        incident_id,
        plan,
        idempotency_key=uuid4(),
        submitted_by=operator_id,
        request_id=f"req_{uuid4().hex[:12]}",
    )
    assert receipt["attempt_id"] is not None
    return incident_id, str(receipt["attempt_id"]), detection.to_at


# =====================================================================
# 1. STEP 1 보완 4개 항목 정밀 검증
# =====================================================================


def test_step1_refinement_lease_heartbeat_prevents_slot_leak_on_long_running_request(ephemeral_redis_url: str):
    """슬롯 lease(예: 350ms)보다 긴 요청(850ms)이 실행 중일 때 하트비트가 슬롯을 연장해 동시성 1을 지킨다."""
    active_key = f"{ACTIVE_ACTION_KEY}:hb:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:hb:{uuid4().hex[:8]}"

    async def _run() -> None:
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            await enable_r2_toggle(
                redis,
                attempt_id="ra_01JHBLEASETST",
                incident_id="inc_01JHBLEASETST",
                max_concurrency=1,
                queue_max=0,  # 대기열 0: 두 번째 요청이 겹치면 즉시 503 ROUTE_OVERLOADED가 나야 함
                queue_timeout_s=0.2,
                max_minutes=5,
                active_key=active_key,
            )
            gate = R2DistributedGate(
                redis,
                active_key=active_key,
                key_prefix=key_prefix,
                lease_ttl_ms=350,
                lease_heartbeat_s=0.1,
            )
            entered = asyncio.Event()

            async def _first_long_holder() -> str:
                async with gate.guard_return_route():
                    entered.set()
                    # 초기 lease_ttl(350ms)의 2.4배 동안 점유
                    await asyncio.sleep(0.85)
                    return "done"

            holder_task = asyncio.create_task(_first_long_holder())
            await entered.wait()
            # 초기 lease 350ms가 이미 지난 550ms 시점에 두 번째 요청 진입 -> 하트비트가 살아 있으므로 반드시 차단!
            await asyncio.sleep(0.55)
            with pytest.raises(ApiError) as blocked:
                async with gate.guard_return_route():
                    pytest.fail("긴 요청이 실행 중인데 슬롯 lease가 만료되어 동시성 상한이 뚫렸습니다.")
            assert (blocked.value.status, blocked.value.code) == (503, "ROUTE_OVERLOADED")
            assert await holder_task == "done"
            assert gate.lease_renewal_count >= 3

            # 첫 요청 종료 직후에는 슬롯이 정상 반납되어 새 요청이 즉시 통과해야 함
            async with gate.guard_return_route() as guarded:
                assert guarded is True
            await disable_r2_toggle(redis, active_key=active_key, key_prefix=key_prefix)

    asyncio.run(_run())


def test_step1_refinement_redis_outage_keeps_local_fallback_protection_while_r2_active(ephemeral_redis_url: str):
    """R2가 켜진 뒤 Redis 장애가 나면 무제한 해제되지 않고 프로세스 로컬 폴백 한도(max_concurrency/queue_max)를 유지한다."""
    active_key = f"{ACTIVE_ACTION_KEY}:fb:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:fb:{uuid4().hex[:8]}"

    class _SwitchableRedis:
        def __init__(self, real_client: Redis) -> None:
            self._real = real_client
            self.broken = False

        async def eval(self, *args, **kwargs):
            if self.broken:
                raise RedisError("injected redis outage")
            return await self._real.eval(*args, **kwargs)

    async def _run() -> None:
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as real_redis:
            await enable_r2_toggle(
                real_redis,
                attempt_id="ra_01JFBPROTECT1",
                incident_id="inc_01JFBPROTECT1",
                max_concurrency=1,
                queue_max=1,
                queue_timeout_s=0.6,
                max_minutes=5,
                active_key=active_key,
            )
            proxy = _SwitchableRedis(real_redis)
            gate = R2DistributedGate(
                proxy,  # type: ignore[arg-type]
                active_key=active_key,
                key_prefix=key_prefix,
            )

            # 1) 정상 상태에서 1회 통과해 활성 R2 토글 스냅샷을 게이트가 관측
            async with gate.guard_return_route() as active_ok:
                assert active_ok is True

            # 2) Redis 연결 단절 주입 -> 이후 동시 3개 요청 시 슬롯 1 + 대기열 1만 허용하고 3번째는 503 거절!
            proxy.broken = True
            active_now = 0
            peak_during_outage = 0

            async def _worker() -> str:
                nonlocal active_now, peak_during_outage
                try:
                    async with gate.guard_return_route():
                        active_now += 1
                        peak_during_outage = max(peak_during_outage, active_now)
                        await asyncio.sleep(0.18)
                        active_now -= 1
                        return "ok"
                except ApiError as err:
                    return f"{err.status}:{err.code}"

            outcomes = await asyncio.gather(_worker(), _worker(), _worker())
            assert peak_during_outage == 1
            assert outcomes.count("ok") == 2
            assert outcomes.count("503:ROUTE_OVERLOADED") == 1
            assert gate.redis_local_fallback_count >= 3
            await disable_r2_toggle(real_redis, active_key=active_key, key_prefix=key_prefix)

    asyncio.run(_run())


def test_step1_refinement_policy_max_minutes_vs_safety_ttl_plus_60s_alignment(ephemeral_redis_url: str):
    """집행은 expires_at(정확히 max_minutes)에 즉시 멈추고, +60s 동안은 만료 감사 레코드만 남으며 초과 설정은 거부한다."""
    active_key = f"{ACTIVE_ACTION_KEY}:ttl:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:ttl:{uuid4().hex[:8]}"

    async def _run() -> None:
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            t0 = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)

            # 정책 최대 시간(5분)을 초과하는 expires_at 주입 시 즉시 거부
            with pytest.raises(ValueError, match="최대 적용 시간"):
                await enable_r2_toggle(
                    redis,
                    attempt_id="ra_01JOVERCAP01",
                    incident_id="inc_01JOVERCAP01",
                    max_minutes=5,
                    now=t0,
                    expires_at=t0 + timedelta(minutes=5, seconds=1),
                    active_key=active_key,
                )

            applied = await enable_r2_toggle(
                redis,
                attempt_id="ra_01JEXACTCAP1",
                incident_id="inc_01JEXACTCAP1",
                max_concurrency=1,
                queue_max=0,
                max_minutes=5,
                now=t0,
                active_key=active_key,
            )
            exact_expiry_ms = applied.state.expires_at_ms
            clock_ms = [exact_expiry_ms - 1]
            gate = R2DistributedGate(
                redis,
                active_key=active_key,
                key_prefix=key_prefix,
                wall_clock_ms=lambda: clock_ms[0],
            )

            # 만료 1ms 전에는 R2 제어 유효(guarded=True)
            async with gate.guard_return_route() as before_exp:
                assert before_exp is True

            # 정확히 만료 시각(expires_at_ms, +60s 안전 TTL이 아직 남아 있는 시점)에는 즉시 BYPASS(guarded=False)
            clock_ms[0] = exact_expiry_ms
            async with gate.guard_return_route() as at_exp:
                assert at_exp is False

            assert await get_active_r2_toggle(redis, now=t0 + timedelta(minutes=5), active_key=active_key) is None
            record = await get_r2_toggle_record(redis, now=t0 + timedelta(minutes=5), active_key=active_key)
            assert record is not None and record.expired is True
            await disable_r2_toggle(redis, active_key=active_key, key_prefix=key_prefix)

    asyncio.run(_run())


# =====================================================================
# 2. W48 5분 지속 재검증 단위 검증 (p95 + 유효 완료율 + 거절률 + 시간 초과율)
# =====================================================================


def test_w48_validation_requires_5_minutes_and_evaluates_completion_and_rejection_rates():
    t0 = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
    before_snap = {
        "detection": {"p95_ms": 4400.0},
        "metrics_baseline": {"p95_ms": 1400.0, "valid_route_rate": 0.95, "rejections": 0, "timeouts": 0},
        "metrics_before": {"p95_ms": 4400.0, "valid_route_rate": 0.90},
    }

    # 1) 4분 50초(29개 10초 창) 정상 -> 아직 5분 미달이므로 pending (순간/단기 회복으로 종료 금지)
    twenty_nine = [
        _window_metric(t0 + timedelta(seconds=10 * i), p95_ms=1300.0, offered=20, valid=19, rejections=0, timeouts=0)
        for i in range(29)
    ]
    pending = evaluate_r2_validation(
        twenty_nine,
        enabled_at=t0,
        evaluated_at=t0 + timedelta(seconds=290),
        incident_before_metrics=before_snap,
    )
    assert pending.decision == "pending"
    assert pending.sustained_healthy_s == 290

    # 2) 정확히 5분(30개 10초 창 = 300초) 연속 p95 <= 3000ms + 완료율/거절률/타임아웃 악화 없음 -> improved
    thirty = [
        *twenty_nine,
        _window_metric(t0 + timedelta(seconds=290), p95_ms=1250.0, offered=20, valid=19, rejections=0, timeouts=0),
    ]
    improved = evaluate_r2_validation(
        thirty,
        enabled_at=t0,
        evaluated_at=t0 + timedelta(seconds=300),
        incident_before_metrics=before_snap,
    )
    assert improved.decision == "improved" and improved.stop_reason == "improved"
    assert improved.rollback_required is False
    assert improved.sustained_healthy_s == 300

    # 3) STEP 5-6: p95가 개선(4400ms -> 1100ms)되고 유효 완료율 75%를 유지하는 R2 의도적 차단(25%)은
    #    불필요한 worse 원복 대신 protection_effective(pending)로 유지한다.
    moderate_shed = [
        _window_metric(t0 + timedelta(seconds=10 * i), p95_ms=1100.0, offered=20, valid=15, rejections=5, timeouts=0)
        for i in range(3)
    ]
    effective = evaluate_r2_validation(
        moderate_shed,
        enabled_at=t0,
        evaluated_at=t0 + timedelta(seconds=30),
        incident_before_metrics=before_snap,
    )
    assert effective.decision == "pending"
    assert effective.rollback_required is False
    assert effective.assessment_state == "protection_effective"

    # 3-b) 과도한 차단(20건 중 12건 거절 = 60%, 유효 완료율 40% < 하한)은 안정화 이후 즉시 worse 판정 & 원복 요구!
    high_rejection = [
        _window_metric(t0 + timedelta(seconds=10 * i), p95_ms=1100.0, offered=20, valid=8, rejections=12, timeouts=0)
        for i in range(5)
    ]
    worse_rej = evaluate_r2_validation(
        high_rejection,
        enabled_at=t0,
        evaluated_at=t0 + timedelta(seconds=50),
        incident_before_metrics=before_snap,
    )
    assert worse_rej.decision == "worse" and worse_rej.stop_reason == "worse"
    assert worse_rej.rollback_required is True
    assert "유효 완료율" in (worse_rej.rollback_reason or "")

    # 4) p95는 낮고 거절은 0이나 유효 완료율이 기준(0.95/0.90) 대비 급락(20건 중 14건 완료 = 0.70, errors=6) -> worse
    low_completion = [
        _window_metric(
            t0 + timedelta(seconds=10 * i),
            p95_ms=1200.0,
            offered=20,
            valid=14,
            rejections=0,
            timeouts=0,
            errors=6,
        )
        for i in range(3)
    ]
    worse_valid = evaluate_r2_validation(
        low_completion,
        enabled_at=t0,
        evaluated_at=t0 + timedelta(seconds=30),
        incident_before_metrics=before_snap,
    )
    assert worse_valid.decision == "worse" and worse_valid.rollback_required is True
    assert any(
        token in (worse_valid.rollback_reason or "")
        for token in ("실제 오류율 증가", "유효 완료율 하락")
    )

    # 5) 5분 만료 시점까지 표본 미달(창당 valid=5 -> 30초 합계 15 < 30)이면 p95가 낮아도 improved 금지 -> no_effect(time_limit)
    low_samples = [
        _window_metric(t0 + timedelta(seconds=10 * i), p95_ms=900.0, offered=5, valid=5, rejections=0, timeouts=0)
        for i in range(30)
    ]
    expired_insufficient = evaluate_r2_validation(
        low_samples,
        enabled_at=t0,
        evaluated_at=t0 + timedelta(minutes=5),
        incident_before_metrics=before_snap,
        action_expired=True,
    )
    assert expired_insufficient.decision == "no_effect"
    assert expired_insufficient.stop_reason == "time_limit"
    assert expired_insufficient.rollback_required is True


# =====================================================================
# 3. 일회용 Redis + PostgreSQL 통합 검증 (실행·복구·5분 재검증·원복·종료)
# =====================================================================


def test_pg_redis_r2_execution_5min_improved_validation_and_normal_close(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """예약 선점 -> Redis R2 토글 적용 -> record_application -> 5분 연속 정상 재검증 -> 원복 해제 & normal_recovered 종료."""
    engine, operator_id = isolated_healing_db
    w48_service = healing_service_module.HealingService(W48RecoveryPolicy(max_concurrency=4, queue_max=50))
    incident_id, attempt_id, detected_at = _create_r2_incident_and_plan(engine, operator_id, w48_service)
    active_key = f"{ACTIVE_ACTION_KEY}:pg1:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:pg1:{uuid4().hex[:8]}"

    async def _run() -> None:
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            current_clock = [detected_at + timedelta(seconds=2)]
            coordinator = R2RecoveryCoordinator(
                redis,
                healing_service=w48_service,
                max_concurrency=4,
                queue_max=50,
                active_key=active_key,
                key_prefix=key_prefix,
                clock=lambda: current_clock[0],
            )

            # 1) claim_reservation -> enable_r2_toggle -> record_application
            applied = await coordinator.execute_reservation(attempt_id)
            assert applied.status == "applied"
            assert applied.enabled_at is not None

            active_toggle = await get_active_r2_toggle(redis, now=current_clock[0], active_key=active_key)
            assert active_toggle is not None and active_toggle.attempt_id == attempt_id

            # 중복 실행 호출 시 재선점/재적용 없이 already_applied 반환
            duplicate = await coordinator.execute_reservation(attempt_id)
            assert duplicate.status == "already_applied"

            # 2) 조치 활성화 시각 이후 10초 경계부터 30개 연속 정상 10초 창(5분 = 300초) 생성
            first_slot_epoch = ((int(applied.enabled_at.timestamp()) // 10) + 1) * 10
            first_slot = datetime.fromtimestamp(first_slot_epoch, tz=timezone.utc)
            healthy_30_windows = [
                _window_metric(
                    first_slot + timedelta(seconds=10 * idx),
                    phase="after_action",
                    is_mock=True,
                    p95_ms=1350.0,
                    offered=20,
                    valid=19,
                    rejections=0,
                    timeouts=0,
                )
                for idx in range(30)
            ]

            # 3분(18개 창) 시점 점검 -> 아직 5분 미달이므로 pending 유지 & 토글 활성 유지
            current_clock[0] = first_slot + timedelta(seconds=180)
            mid_check = await coordinator.validate_and_finalize(
                attempt_id,
                after_action_metrics=healthy_30_windows[:18],
            )
            assert mid_check.status == "pending"
            assert await get_active_r2_toggle(redis, now=current_clock[0], active_key=active_key) is not None

            # 5분(30개 창 완료) 시점 점검 -> improved 확정, 보호 토글 정리 기록, 사건 normal_recovered 종료
            current_clock[0] = first_slot + timedelta(seconds=300)
            final_check = await coordinator.validate_and_finalize(
                attempt_id,
                after_action_metrics=healthy_30_windows,
            )
            assert final_check.status == "improved"
            assert final_check.validation_result == "improved"
            assert final_check.incident_closed is True
            assert final_check.final_mode == "normal_recovered"
            assert await get_active_r2_toggle(redis, now=current_clock[0], active_key=active_key) is None

            detail = healing_service_module.incident_detail(incident_id)
            assert detail.status == "closed"
            assert detail.final_mode == "normal_recovered"
            assert len(detail.recovery_attempts) == 1
            att = detail.recovery_attempts[0]
            assert att["validation_result"] == "improved"
            assert att["stop_reason"] == "improved"
            assert att["action_disabled_at"] is not None
            assert len(att["after_metrics"]["evidence_refs"]) == 30

    asyncio.run(_run())


@pytest.mark.parametrize("failure_case", ["worse_rejection", "time_limit_no_effect"])
def test_pg_redis_r2_rollback_before_validation_on_worse_or_timeout_and_close_unresolved(
    isolated_healing_db,
    ephemeral_redis_url: str,
    failure_case: str,
):
    """악화(거절률 증가) 또는 시간 만료(효과 없음) 시 원복을 먼저 기록하고(008 트리거 준수) unresolved로 종료한다."""
    engine, operator_id = isolated_healing_db
    w48_service = healing_service_module.HealingService(W48RecoveryPolicy(max_concurrency=4, queue_max=50))
    incident_id, attempt_id, detected_at = _create_r2_incident_and_plan(engine, operator_id, w48_service)
    active_key = f"{ACTIVE_ACTION_KEY}:pg2:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:pg2:{uuid4().hex[:8]}"

    async def _run() -> None:
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            t_apply = detected_at + timedelta(seconds=2)
            coordinator = R2RecoveryCoordinator(
                redis,
                healing_service=w48_service,
                active_key=active_key,
                key_prefix=key_prefix,
                clock=lambda: t_apply,
            )
            applied = await coordinator.execute_reservation(attempt_id, now=t_apply)
            assert applied.status == "applied" and applied.enabled_at is not None

            first_slot_epoch = ((int(applied.enabled_at.timestamp()) // 10) + 1) * 10
            first_slot = datetime.fromtimestamp(first_slot_epoch, tz=timezone.utc)

            if failure_case == "worse_rejection":
                # p95는 1400ms이나 거절률이 35%(유효 완료율 13/20=0.65 < 0.70)로 급증 -> 20초 안정화 후 30초 관측으로 원복(worse)
                bad_windows = [
                    _window_metric(
                        first_slot + timedelta(seconds=10 * idx),
                        p95_ms=1400.0,
                        offered=20,
                        valid=13,
                        rejections=7,
                        timeouts=0,
                    )
                    for idx in range(5)
                ]
                eval_at = first_slot + timedelta(seconds=50)
                receipt = await coordinator.validate_and_finalize(
                    attempt_id,
                    evaluated_at=eval_at,
                    after_action_metrics=bad_windows,
                )
                assert receipt.status == "rolled_back_worse"
                assert receipt.validation_result == "worse"
                assert receipt.stop_reason == "worse"
            else:
                # 6분(360초) 최대 활성 시간 만료까지 p95=3600ms로 미개선 -> 원복 후 no_effect(time_limit)
                unimproved_windows = [
                    _window_metric(
                        first_slot + timedelta(seconds=10 * idx),
                        p95_ms=3600.0,
                        offered=20,
                        valid=18,
                        rejections=1,
                        timeouts=1,
                    )
                    for idx in range(12)
                ]
                eval_at = applied.enabled_at + timedelta(minutes=6, seconds=5)
                receipt = await coordinator.validate_and_finalize(
                    attempt_id,
                    evaluated_at=eval_at,
                    after_action_metrics=unimproved_windows,
                )
                assert receipt.status == "rolled_back_no_effect"
                assert receipt.validation_result == "no_effect"
                assert receipt.stop_reason == "time_limit"

            assert receipt.rolled_back is True
            assert receipt.incident_closed is True
            assert receipt.final_mode == "unresolved"
            assert await get_active_r2_toggle(redis, now=eval_at, active_key=active_key) is None

            detail = healing_service_module.incident_detail(incident_id)
            assert detail.status == "closed"
            assert detail.final_mode == "unresolved"
            att = detail.recovery_attempts[0]
            assert att["action_disabled_at"] is not None
            assert att["rollback_reason"]
            # 사건 이력 순서 검증: disabled(원복) 이벤트가 validated 이벤트보다 반드시 먼저 기록되어야 함
            notes = [ev["note"] for ev in detail.status_history if ev["ref_id"] == attempt_id]
            assert notes.index("disabled") < notes.index("validated") < notes.index("closed")

    asyncio.run(_run())


def test_pg_redis_crash_recovery_conflict_failure_and_db_redis_reconciliation(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """① 토글 적용 직후 크래시(DB claimed) 복구, ② Redis 유실 복원, ③ 충돌 시 application_failed, ④ 종료 후 고아 토글 정리."""
    engine, operator_id = isolated_healing_db
    w48_service = healing_service_module.HealingService(W48RecoveryPolicy(max_concurrency=4, queue_max=50))
    incident_id, attempt_id, detected_at = _create_r2_incident_and_plan(
        engine, operator_id, w48_service, live=True
    )
    active_key = f"{ACTIVE_ACTION_KEY}:pg3:{uuid4().hex[:8]}"
    key_prefix = f"policy:route:r2:pg3:{uuid4().hex[:8]}"

    async def _run() -> None:
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            # ① Worker 1이 claim_reservation + enable_r2_toggle 직후 record_application 전에 크래시한 상황 재현
            claimed = w48_service.claim_reservation(attempt_id)
            assert claimed is not None and claimed["status"] == "claimed"
            t_crash = claimed["claimed_at"] + timedelta(seconds=1)
            crash_toggle = await enable_r2_toggle(
                redis,
                attempt_id=attempt_id,
                incident_id=incident_id,
                max_concurrency=4,
                queue_max=50,
                now=t_crash,
                active_key=active_key,
            )
            assert healing_service_module.get_reservation(attempt_id)["status"] == "claimed"
            assert healing_service_module.incident_detail(incident_id).recovery_attempts == []

            # 재시작된 Coordinator가 reconcile_incident()를 호출 -> 기존 토글의 enabled_at을 그대로 채택해 DB에 applied 기록!
            coordinator = R2RecoveryCoordinator(
                redis,
                healing_service=w48_service,
                active_key=active_key,
                key_prefix=key_prefix,
                clock=lambda: t_crash + timedelta(seconds=10),
            )
            actions = await coordinator.reconcile_incident(incident_id)
            assert f"recovered_claimed_application:{attempt_id}" in actions
            assert healing_service_module.get_reservation(attempt_id)["status"] == "applied"
            detail = healing_service_module.incident_detail(incident_id)
            assert len(detail.recovery_attempts) == 1
            assert detail.recovery_attempts[0]["action_enabled_at"] == crash_toggle.state.enabled_at

            # ② Redis 재시작으로 키가 유실된 상황 -> reconcile_incident가 남은 만료 시각까지 토글 복원
            await redis.delete(active_key)
            assert await get_active_r2_toggle(redis, now=t_crash + timedelta(seconds=20), active_key=active_key) is None
            restored_actions = await coordinator.reconcile_incident(incident_id, now=t_crash + timedelta(seconds=20))
            assert "reconcile:restored_missing_toggle" in restored_actions
            restored = await get_active_r2_toggle(
                redis, now=t_crash + timedelta(seconds=20), active_key=active_key
            )
            assert restored is not None and restored.attempt_id == attempt_id

            # ③ 다른 사건의 예약이 동일 Redis 키에 적용을 시도하면 충돌을 감지하고 application_failed로 안전하게 기록
            other_iid, other_aid, other_det_at = _create_r2_incident_and_plan(engine, operator_id, w48_service)
            conflict_res = await coordinator.execute_reservation(
                other_aid,
                now=max(other_det_at, t_crash) + timedelta(seconds=25),
            )
            assert conflict_res.status == "application_failed"
            assert healing_service_module.get_reservation(other_aid)["status"] == "failed"

            # ④ 첫 사건이 만료 원복·종료된 뒤 만약 고아 토글이 다시 생겨도 reconcile_incident가 즉시 제거
            await coordinator.validate_and_finalize(
                attempt_id,
                evaluated_at=crash_toggle.state.enabled_at + timedelta(minutes=6, seconds=5),
            )
            assert healing_service_module.incident_detail(incident_id).status == "closed"
            await enable_r2_toggle(
                redis,
                attempt_id=attempt_id,
                incident_id=incident_id,
                now=t_crash + timedelta(minutes=6),
                active_key=active_key,
            )
            closed_cleanup = await coordinator.reconcile_incident(
                incident_id,
                now=t_crash + timedelta(minutes=6, seconds=1),
            )
            assert f"disabled_closed_incident_toggle:{attempt_id}" in closed_cleanup
            assert await get_active_r2_toggle(
                redis, now=t_crash + timedelta(minutes=6, seconds=1), active_key=active_key
            ) is None

    asyncio.run(_run())


def test_step2_preserves_healing_lab_demo(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from types import SimpleNamespace
    from api.deps import get_current_user

    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("HEALING_LAB_ENABLED", "true")
    monkeypatch.setattr(healing_lab_executor, "STORE", tmp_path)
    headers = {"x-healing-lab": "noldaga-local-healing-lab"}
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        user_id="usr_admin_test", role="admin", roles=("admin",), revocation_checked=True
    )
    try:
        with TestClient(app) as client:
            res = client.post("/api/v1/admin/operations/runs", json={"scenario": "A1"}, headers=headers)
            assert res.status_code == 202
            rid = res.json()["id"]
            for _ in range(40):
                polled = client.get(f"/api/v1/admin/operations/runs/{rid}", headers=headers)
                if polled.json()["status"] != "running":
                    break
                time.sleep(0.05)
            assert polled.json()["status"] == "completed"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
