"""Auto-Healing STEP 3 전용 Healing Worker E2E 및 경계 계약 검증 테스트.

검증 범위:
1. 격리 PostgreSQL(001~037) + 일회용 Redis + W48RecoveryPolicy 주입 환경에서
   사건 선점 → Diagnosis/Recovery → A19 자동 제출 → R2 실행 → 5분 재검증 → 정상 종료 전 구간 E2E.
2. 다영님 최종 인계 계약 준수:
   - `persist_run` 콜백 중 선점 상실(409) 시 원래 409를 감지해 즉시 중단하고 타 워커 선점을 해제하지 않음.
   - 워커 재시작·재시도 시 기존 판단·실행 ID(`agent_run_id`)·`diagnosis_record`·`idempotency_key` 보존(모델 재호출 0회).
   - 동일 사건·동일 예약에 대한 중복 실행 방지.
3. `docker/compose/compose.yaml` 전용 `healing-worker` 서비스 정의 검증.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
import yaml

from api.healing.policy import W48RecoveryPolicy
from api.healing.r2_runtime import get_active_r2_toggle
from api.jobs.healing_worker import (
    AutoHealingWorker,
    W48HealingServiceFacade,
    WorkerCheckpointStore,
    deterministic_idempotency_key,
)
from api.schemas.healing import DetectionInput
from api.services import healing
from tests.healing.test_w49_w50_step2_execution import (
    _window_metric,
    ephemeral_postgres_urls,
    ephemeral_redis_url,
    isolated_healing_db,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _create_live_overload_incident(*, minutes_ago: int = 25) -> tuple[str, datetime]:
    """실제 PostgreSQL에 실서비스(live) baseline + 과부하 사건을 기록한다."""
    base_start = (
        datetime.now(timezone.utc).replace(second=0, microsecond=0)
        - timedelta(minutes=minutes_ago)
    )
    for offset in (30, 20, 10):
        healing.record_route_metric(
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
    fault_ids = [
        healing.record_route_metric(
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
    detection = DetectionInput(
        from_at=base_start,
        to_at=base_start + timedelta(seconds=30),
        sample_count=54,
        p95_ms=4350.0,
        threshold_exceeded_for_s=30,
        sample_status="valid",
        upstream_status="normal",
    )
    incident_id = healing.record_detection(
        detection=detection,
        detection_rule="p95_ms > 3000 for 30s",
        failure_domain="internal_route",
        metric_ids=fault_ids,
    )
    return incident_id, base_start


def _make_fixed_judges(call_counts: dict[str, int]):
    def diagnosis_judge(context: dict[str, Any]) -> dict[str, Any]:
        call_counts["diagnosis"] += 1
        assert "claim_token" not in context
        assert "idempotency_key" not in context
        assert "submitted_by" not in context
        return {
            "cause": "capacity",
            "evidence_refs": [context["metric_id"]],
        }

    def recovery_judge(context: dict[str, Any]) -> dict[str, Any]:
        call_counts["recovery"] += 1
        assert "claim_token" not in context
        assert "idempotency_key" not in context
        assert "submitted_by" not in context
        return {
            "decision": "select",
            "action": "bounded_queue_adjust",
            "reason": "W48 정책 허용 조건 충족에 따른 R2 자동 복구 선택",
            "evidence_refs": context["evidence_refs"],
        }

    return diagnosis_judge, recovery_judge


def test_step3_e2e_worker_claim_submit_execute_validate_and_close(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """사건 선점 → Diagnosis/Recovery → A19 자동 제출 → R2 실행 → 5분 재검증 → 정상 종료 E2E."""
    incident_id, base = _create_live_overload_incident(minutes_ago=60)
    calls = {"diagnosis": 0, "recovery": 0}
    diag_judge, rec_judge = _make_fixed_judges(calls)
    active_key = f"policy:route:active:step3:e2e:{uuid4().hex[:8]}"
    prefix = f"r2:step3:e2e:{uuid4().hex[:8]}:"

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            clock_now = [datetime.now(timezone.utc)]
            worker = AutoHealingWorker(
                worker_id="healing-worker-e2e-1",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                service=W48HealingServiceFacade(policy=W48RecoveryPolicy(max_concurrency=4, queue_max=50)),
                active_key=active_key,
                key_prefix=prefix,
                clock=lambda: clock_now[0],
            )
            await worker.reconcile_startup()

            # 1) 사건 선점 → 판단 → 진단 저장 → A19 자동 제출
            inc_receipt = await worker.process_one_incident()
            assert inc_receipt.status == "submitted", inc_receipt
            assert inc_receipt.incident_id == incident_id
            assert inc_receipt.attempt_id is not None
            assert inc_receipt.agent_run_id is not None
            assert inc_receipt.idempotency_key == str(
                deterministic_idempotency_key(incident_id, inc_receipt.agent_run_id)
            )
            assert calls == {"diagnosis": 1, "recovery": 1}

            # 중복 선점 방지 확인: 같은 사건에 대해 추가 선점은 idle
            second_worker = AutoHealingWorker(
                worker_id="healing-worker-e2e-2",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                active_key=active_key,
                key_prefix=prefix,
                clock=lambda: clock_now[0],
            )
            assert (await second_worker.process_one_incident()).status == "idle"

            # 2) 예약 선점 → Redis R2 토글 적용 → DB 적용 기록
            exec_receipts = await worker.process_pending_reservations()
            assert len(exec_receipts) == 1
            assert exec_receipts[0].status == "applied"
            assert exec_receipts[0].attempt_id == inc_receipt.attempt_id
            toggle = await get_active_r2_toggle(redis, now=clock_now[0], active_key=active_key)
            assert toggle is not None and toggle.attempt_id == inc_receipt.attempt_id

            # 중복 실행 방지 확인: 이미 applied 상태이므로 대기 예약 0건
            assert await worker.process_pending_reservations() == []

            # 3) 5분(300초) 연속 정상 지표 수집 후 재검증 → 정상 복귀 종료
            enabled_at = exec_receipts[0].enabled_at
            assert enabled_at is not None
            window_start = enabled_at.replace(
                second=(enabled_at.second // 10) * 10,
                microsecond=0,
            ) + timedelta(seconds=10)
            healthy_series = [
                _window_metric(
                    window_start + timedelta(seconds=10 * idx),
                    phase="after_action",
                    is_mock=False,
                    p95_ms=850.0,
                    offered=20,
                    valid=19,
                    rejections=0,
                    timeouts=0,
                )
                for idx in range(30)
            ]
            eval_at = window_start + timedelta(seconds=300)
            clock_now[0] = eval_at
            val_receipts = await worker.validate_active_attempts(
                after_action_metrics=healthy_series,
                evaluated_at=eval_at,
                auto_close=True,
            )
            assert len(val_receipts) == 1
            assert val_receipts[0].status == "improved"
            assert val_receipts[0].incident_closed is True
            assert val_receipts[0].final_mode == "normal_recovered"
            assert await get_active_r2_toggle(redis, now=eval_at, active_key=active_key) is None

            detail = healing.incident_detail(incident_id)
            assert detail.status == "closed"
            assert detail.final_mode == "normal_recovered"

    asyncio.run(_run())


def test_step3_worker_detects_original_409_in_persist_run_and_preserves_other_claim(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """`persist_run` 중 선점 상실(409) 발생 시 원래 409를 감지해 즉시 중단하고 타 워커 선점을 해제하지 않는다."""
    incident_id, _ = _create_live_overload_incident(minutes_ago=45)
    calls = {"diagnosis": 0, "recovery": 0}
    other_claim: dict[str, Any] = {}

    def diag_judge_that_loses_claim(context: dict[str, Any]) -> dict[str, Any]:
        calls["diagnosis"] += 1
        with healing.store.transaction() as db:
            db.execute(
                text(
                    "UPDATE incident_agent_claims "
                    "SET claimed_at = now() - interval '60 seconds', "
                    "    lease_expires_at = now() - interval '5 seconds' "
                    "WHERE incident_id = :iid"
                ),
                {"iid": incident_id},
            )
        stolen = healing.claim_incident_for_agent("healing-worker-new-owner", failure_domains=["internal_route"])
        assert stolen is not None
        other_claim.update(stolen)
        return {
            "cause": "capacity",
            "evidence_refs": [context["metric_id"]],
        }

    def rec_judge(context: dict[str, Any]) -> dict[str, Any]:
        calls["recovery"] += 1
        return {
            "decision": "select",
            "action": "bounded_queue_adjust",
            "reason": "R2",
            "evidence_refs": context["evidence_refs"],
        }

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            worker = AutoHealingWorker(
                worker_id="healing-worker-stale-owner",
                redis=redis,
                diagnosis_judge=diag_judge_that_loses_claim,
                recovery_judge=rec_judge,
                renew_interval_s=60.0,
            )
            receipt = await worker.process_one_incident()
            assert receipt.status == "claim_lost_409"
            assert receipt.incident_id == incident_id

            # 새 선점자의 선점은 해제되지 않고 그대로 활성 상태 유지
            renewed = healing.renew_incident_claim(incident_id, other_claim["claim_token"])
            assert renewed["worker_id"] == "healing-worker-new-owner"
            assert healing.list_pending_reservations() == []

    asyncio.run(_run())


def test_step3_worker_restart_reuses_checkpoint_judgment_run_id_and_idempotency_key(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """워커 재시작 후에도 기존 판단·실행 ID·diagnosis_record·idempotency_key를 재사용하고 모델을 재호출하지 않는다."""
    incident_id, _ = _create_live_overload_incident(minutes_ago=30)
    calls = {"diagnosis": 0, "recovery": 0}
    diag_judge, rec_judge = _make_fixed_judges(calls)
    ckpt_prefix = f"healing:worker:ckpt:test:{uuid4().hex[:8]}:"

    class _FailOnceSubmitFacade(W48HealingServiceFacade):
        def __init__(self):
            super().__init__(policy=W48RecoveryPolicy())
            self.submit_attempts = 0
            self.seen_keys: list[str] = []
            self.seen_run_ids: list[str] = []

        def submit_agent_plan(
            self,
            incident_id,
            plan,
            *,
            agent_run_id,
            submitted_by,
            idempotency_key,
            request_id,
            claim_token=None,
        ):
            self.submit_attempts += 1
            self.seen_keys.append(str(idempotency_key))
            self.seen_run_ids.append(agent_run_id)
            if self.submit_attempts == 1:
                raise RuntimeError("simulated_crash_before_submit_ack")
            return super().submit_agent_plan(
                incident_id,
                plan,
                agent_run_id=agent_run_id,
                submitted_by=submitted_by,
                idempotency_key=idempotency_key,
                request_id=request_id,
                claim_token=claim_token,
            )

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            facade = _FailOnceSubmitFacade()
            store = WorkerCheckpointStore(redis, key_prefix=ckpt_prefix)

            # 1차 워커: 판단·진단 저장 후 A19 제출 직전 크래시 시뮬레이션
            worker1 = AutoHealingWorker(
                worker_id="healing-worker-restart-1",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                service=facade,
                checkpoint_store=store,
            )
            r1 = await worker1.process_one_incident()
            assert r1.status == "failed_released"
            assert calls == {"diagnosis": 1, "recovery": 1}

            # 재선점 가능하도록 retry_after를 과거로 조정(재시작 직후 재선점 시뮬레이션)
            with healing.store.transaction() as db:
                db.execute(
                    text(
                        "UPDATE incident_agent_claims "
                        "SET claimed_at = now() - interval '60 seconds', "
                        "    lease_expires_at = now() - interval '5 seconds', "
                        "    retry_not_before = now() - interval '1 second' "
                        "WHERE incident_id = :iid"
                    ),
                    {"iid": incident_id},
                )

            # 2차 워커(재시작): Redis 체크포인트에서 기존 판단·run_id·멱등 키 복원 → 모델 재호출 0회
            worker2 = AutoHealingWorker(
                worker_id="healing-worker-restart-2",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                service=facade,
                checkpoint_store=WorkerCheckpointStore(redis, key_prefix=ckpt_prefix),
            )
            r2 = await worker2.process_one_incident()
            assert r2.status == "submitted", r2
            assert r2.reused_checkpoint is True
            assert calls == {"diagnosis": 1, "recovery": 1}
            assert len(facade.seen_keys) == 2
            assert facade.seen_keys[0] == facade.seen_keys[1]
            assert facade.seen_run_ids[0] == facade.seen_run_ids[1]

    asyncio.run(_run())


def test_step3_docker_compose_wires_dedicated_healing_worker():
    """`docker/compose/compose.yaml`에 전용 `healing-worker`가 안전하게 연결되어 있는지 검증."""
    compose_path = REPO_ROOT / "docker" / "compose" / "compose.yaml"
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = data["services"]
    assert "healing-worker" in services
    hw = services["healing-worker"]
    assert hw["container_name"] == "nol-healing-worker"
    assert hw["command"] == ["python", "-m", "api.jobs.healing_worker"]
    env = hw["environment"]
    assert env["REDIS_URL"] == "redis://redis:6379/0"
    assert "POSTGRES_PASSWORD" not in env
    assert "api" in hw["depends_on"]
    assert "redis" in hw["depends_on"]
