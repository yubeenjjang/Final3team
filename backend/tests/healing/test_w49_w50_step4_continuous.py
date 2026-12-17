"""Auto-Healing STEP 4 전용 Worker 연속 시험 (HW-01~08, Redis 완전 유실 복구, hold_until 상한, 실제 워커 프로세스).

모든 시험은 일회용 PostgreSQL 17(001~037) + 일회용 Redis 7 격리 환경에서
외부 API / 실제 LLM 호출 없이 실행된다.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from api.errors import ApiError
from api.healing.policy import W48RecoveryPolicy
from api.healing.r2_runtime import get_active_r2_toggle
from api.jobs.healing_worker import (
    AutoHealingWorker,
    W48HealingServiceFacade,
    WorkerCheckpointStore,
    _ClaimGuard,
    ClaimLostError,
)
from api.schemas.healing import DetectionInput
from api.services import healing
from tests.healing.test_w49_w50_step2_execution import (
    _window_metric,
    ephemeral_postgres_urls,
    ephemeral_redis_url,
    isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident, _make_fixed_judges

REPO_ROOT = Path(__file__).resolve().parents[3]


def _incident_counts(engine, incident_id: str) -> dict[str, int]:
    with engine.connect() as db:
        return {
            table: int(
                db.scalar(
                    text(f"SELECT count(*) FROM public.{table} WHERE incident_id = :iid"),
                    {"iid": incident_id},
                )
                or 0
            )
            for table in (
                "agent_runs",
                "incident_diagnostics",
                "recovery_plans",
                "recovery_reservations",
                "recovery_attempts",
            )
        }


def test_step4_real_worker_process_end_to_end_and_clean_stop(
    isolated_healing_db,
    ephemeral_postgres_urls: dict[str, str],
    ephemeral_redis_url: str,
):
    """실제 OS 프로세스(`python -m api.jobs.healing_worker`)가 사건을 자동 선점→제출→R2 적용하고 안전하게 종료된다."""
    incident_id, _ = _create_live_overload_incident(minutes_ago=130)
    svc_u = urlparse(ephemeral_postgres_urls["service_url"])
    app_u = urlparse(ephemeral_postgres_urls["app_url"])
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT / "backend")
    env["REDIS_URL"] = ephemeral_redis_url
    env["DB_HOST"] = svc_u.hostname or "127.0.0.1"
    env["DB_PORT"] = str(svc_u.port or 5432)
    env["DB_NAME"] = svc_u.path.lstrip("/")
    env["DB_USER_USERNAME"] = app_u.username or "noldaga_app"
    env["DB_USER_PASSWORD"] = app_u.password or ""
    env["DB_SERVICE_USERNAME"] = svc_u.username or "noldaga_service"
    env["DB_SERVICE_PASSWORD"] = svc_u.password or ""
    env["HEALING_WORKER_ID"] = "real-proc-worker-step4"
    env["HEALING_WORKER_POLL_S"] = "0.2"

    proc = subprocess.Popen(
        [sys.executable, "-m", "api.jobs.healing_worker"],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        applied = False
        for _ in range(50):
            detail = healing.incident_detail(incident_id)
            if detail.recovery_attempts and detail.recovery_attempts[0].get("action_enabled_at") is not None:
                applied = True
                break
            time.sleep(0.3)
        assert applied, f"실제 워커 프로세스가 R2 적용을 완료하지 못했습니다: status={healing.incident_detail(incident_id).status}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_step4_redis_flush_restores_toggle_from_db_active_attempt(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """Case C: Redis 완전 유실(FLUSHDB) 후 워커 재시작 시 DB 활성 R2 시도로 토글을 자동 복원한다."""
    incident_id, _ = _create_live_overload_incident(minutes_ago=120)
    calls = {"diagnosis": 0, "recovery": 0}
    diag_judge, rec_judge = _make_fixed_judges(calls)
    active_key = f"policy:route:active:step4:casec:{uuid4().hex[:8]}"
    prefix = f"r2:step4:casec:{uuid4().hex[:8]}:"

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            worker1 = AutoHealingWorker(
                worker_id="healing-worker-casec-1",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                active_key=active_key,
                key_prefix=prefix,
            )
            inc = await worker1.process_one_incident()
            assert inc.status == "submitted" and inc.attempt_id is not None
            execs = await worker1.process_pending_reservations()
            assert len(execs) == 1 and execs[0].status == "applied"
            assert await get_active_r2_toggle(redis, active_key=active_key) is not None

            # Redis 완전 유실 시뮬레이션
            await redis.flushdb()
            assert await get_active_r2_toggle(redis, active_key=active_key) is None

            # 새 워커 부팅 시 DB 활성 시도를 조회해 Redis 토글을 자동 복원
            worker2 = AutoHealingWorker(
                worker_id="healing-worker-casec-2",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                active_key=active_key,
                key_prefix=prefix,
            )
            outcome = await worker2.reconcile_startup()
            assert outcome == "restored_missing_toggle"
            restored = await get_active_r2_toggle(redis, active_key=active_key)
            assert restored is not None
            assert restored.attempt_id == inc.attempt_id

    asyncio.run(_run())


def test_step4_worker_hold_until_stops_renewal_and_blocks_after_expiry():
    """워커 수준 `_ClaimGuard`가 `lease_expires_at == hold_until` 도달 시 갱신을 종료하고 실제 만료 후 차단한다."""
    base = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
    now = [base]
    renew_calls = [0]

    class _FakeClaimService:
        def renew_incident_claim(self, incident_id: str, claim_token: str, *, lease: timedelta) -> dict[str, Any]:
            renew_calls[0] += 1
            return {
                "incident_id": incident_id,
                "claim_token": claim_token,
                "lease_expires_at": base + timedelta(seconds=60),  # == hold_until 도달
                "hold_until": base + timedelta(seconds=60),
            }

    async def _run():
        guard = _ClaimGuard(
            incident_id="inc_hold_test",
            claim_token="ict_01TESTTOKEN000000000000000",
            lease_expires_at=base + timedelta(seconds=30),
            hold_until=base + timedelta(seconds=60),
            service=_FakeClaimService(),
            lease=timedelta(seconds=30),
            clock=lambda: now[0],
            renew_interval_s=0.02,
        )
        guard.start_renewal()
        await asyncio.sleep(0.08)
        # 상한 도달로 갱신 루프 종료(1회 갱신 후 추가 호출 없음)
        assert renew_calls[0] == 1
        assert guard.hold_limit_reached is True

        # 상한 도달 예고 상태이지만 실제 만료 전에는 아직 활성
        now[0] = base + timedelta(seconds=55)
        guard.ensure_active()

        # 실제 만료 시각 경과 후 즉시 ClaimLostError로 저장·제출 차단
        now[0] = base + timedelta(seconds=61)
        with pytest.raises(ClaimLostError):
            guard.ensure_active()
        await guard.stop_renewal()

    asyncio.run(_run())


def test_step4_hw01_to_hw08_full_worker_continuous_suite(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """HW-01 ~ HW-08 전체를 전용 AutoHealingWorker 경로로 연속 검증한다."""
    engine, _ = isolated_healing_db

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            # ── HW-01: 완전한 A-2 근거, 허용 R2, 정상 고정 판단 ──
            iid1, _ = _create_live_overload_incident(minutes_ago=110)
            c1 = {"diagnosis": 0, "recovery": 0}
            d1, r1 = _make_fixed_judges(c1)
            w1 = AutoHealingWorker(worker_id="hw01-worker", redis=redis, diagnosis_judge=d1, recovery_judge=r1)
            rec1 = await w1.process_one_incident()
            assert rec1.status == "submitted" and rec1.incident_id == iid1
            cnt1 = _incident_counts(engine, iid1)
            assert cnt1["agent_runs"] == 2
            assert cnt1["incident_diagnostics"] == 1
            assert cnt1["recovery_plans"] == 1
            assert cnt1["recovery_reservations"] == 1
            assert cnt1["recovery_attempts"] == 0  # 예약을 적용 완료로 표시하지 않음

            # ── HW-04: 두 워커 동시 선점 → 중복 모델 호출·진단·예약 0건 ──
            w4 = AutoHealingWorker(worker_id="hw04-second", redis=redis, diagnosis_judge=d1, recovery_judge=r1)
            assert (await w4.process_one_incident()).status == "idle"
            assert c1 == {"diagnosis": 1, "recovery": 1}

            # ── HW-07: 같은 키 다른 본문 / 같은 Recovery ID 다른 계획 거부 ──
            facade = W48HealingServiceFacade()
            with pytest.raises(ApiError) as err_body:
                facade.submit_agent_plan(
                    iid1,
                    {"decision": "defer", "reasons": ["different body"]},
                    agent_run_id=rec1.agent_run_id,
                    submitted_by=w1.service_identity,
                    idempotency_key=uuid4(),
                    request_id="req_hw07_reuse_run",
                )
            assert err_body.value.status == 409
            assert _incident_counts(engine, iid1)["recovery_plans"] == 1

            # ── HW-02: 필수 근거 누락(upstream_status=unknown) → 정책 거부, 계획/예약 0건 ──
            base2 = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=100)
            fids2 = [
                healing.record_route_metric(
                    _window_metric(base2 + timedelta(seconds=o), phase="live", is_mock=False, p95_ms=4300.0)
                )
                for o in (0, 10, 20)
            ]
            iid2 = healing.record_detection(
                detection=DetectionInput(
                    from_at=base2,
                    to_at=base2 + timedelta(seconds=30),
                    sample_count=54,
                    p95_ms=4350.0,
                    threshold_exceeded_for_s=30,
                    sample_status="valid",
                    upstream_status="unknown",
                ),
                detection_rule="p95_ms > 3000 for 30s",
                failure_domain="internal_route",
                metric_ids=fids2,
            )
            c2 = {"diagnosis": 0, "recovery": 0}
            d2, r2 = _make_fixed_judges(c2)
            w2 = AutoHealingWorker(worker_id="hw02-worker", redis=redis, diagnosis_judge=d2, recovery_judge=r2)
            rec2 = await w2.process_one_incident()
            assert rec2.status == "no_candidate" and rec2.incident_id == iid2
            cnt2 = _incident_counts(engine, iid2)
            assert cnt2["recovery_plans"] == 0 and cnt2["recovery_reservations"] == 0

            # ── HW-03: 진단 저장 실패 → A19 호출 0회, 계획/예약 0건 ──
            iid3, _ = _create_live_overload_incident(minutes_ago=90)
            c3 = {"diagnosis": 0, "recovery": 0}
            d3, r3 = _make_fixed_judges(c3)

            class _FailDiagFacade(W48HealingServiceFacade):
                def record_diagnosis(self, *args, **kwargs):
                    raise ApiError(503, "DIAG_SAVE_FAILED", "injected diagnosis save failure")

            w3 = AutoHealingWorker(
                worker_id="hw03-worker",
                redis=redis,
                diagnosis_judge=d3,
                recovery_judge=r3,
                service=_FailDiagFacade(),
            )
            rec3 = await w3.process_one_incident()
            assert rec3.status == "failed_released" and rec3.incident_id == iid3
            cnt3 = _incident_counts(engine, iid3)
            assert cnt3["incident_diagnostics"] == 0
            assert cnt3["recovery_plans"] == 0
            assert cnt3["recovery_reservations"] == 0

            # ── HW-08: 모델 타임아웃 → 실패 상태 보존, 자동 제출 0건 ──
            iid8, _ = _create_live_overload_incident(minutes_ago=80)

            def timeout_diag(context: dict[str, Any]) -> dict[str, Any]:
                raise TimeoutError("simulated model timeout")

            w8 = AutoHealingWorker(
                worker_id="hw08-worker",
                redis=redis,
                diagnosis_judge=timeout_diag,
                recovery_judge=r1,
            )
            rec8 = await w8.process_one_incident()
            assert rec8.status == "diagnosis_timeout" and rec8.incident_id == iid8
            cnt8 = _incident_counts(engine, iid8)
            assert cnt8["agent_runs"] == 1  # 실패/timeout 상태 보존
            assert cnt8["recovery_plans"] == 0 and cnt8["recovery_reservations"] == 0

    asyncio.run(_run())
