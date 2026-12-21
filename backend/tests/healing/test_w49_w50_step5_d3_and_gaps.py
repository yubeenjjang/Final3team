"""STEP 5-1 [D3] 결합 장애(응답 유실 + Redis 유실 + 워커 재시작) 및 [R1] 다중 워커 Case C 정합성 시험."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from redis.asyncio import Redis
from sqlalchemy import text

from api.healing.policy import W48RecoveryPolicy
from api.healing.r2_runtime import get_active_r2_toggle
from api.jobs.healing_worker import (
    AutoHealingWorker,
    W48HealingServiceFacade,
    WorkerCheckpointStore,
)
from api.services import healing
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls,
    ephemeral_redis_url,
    isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident, _make_fixed_judges
from tests.healing.test_w49_w50_step4_continuous import _incident_counts


def test_step5_d3_response_lost_redis_flush_and_worker_restart_prevents_duplicate_submit(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """[D3] A19 서버 커밋 후 응답 유실 + Redis FLUSHDB + 워커 재시작이 겹쳐도 중복 모델 호출·중복 제출 0건."""
    engine, _ = isolated_healing_db
    incident_id, _ = _create_live_overload_incident(minutes_ago=150)
    calls = {"diagnosis": 0, "recovery": 0}
    diag_judge, rec_judge = _make_fixed_judges(calls)
    ckpt_prefix = f"healing:worker:ckpt:d3:{uuid4().hex[:8]}:"

    class _CommitThenLoseResponseFacade(W48HealingServiceFacade):
        def __init__(self):
            super().__init__(policy=W48RecoveryPolicy())
            self.committed_receipt: dict | None = None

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
            # 서버 DB에는 정상 커밋되지만, 워커가 응답을 받기 직전 네트워크/프로세스 크래시 발생
            self.committed_receipt = super().submit_agent_plan(
                incident_id,
                plan,
                agent_run_id=agent_run_id,
                submitted_by=submitted_by,
                idempotency_key=idempotency_key,
                request_id=request_id,
                claim_token=claim_token,
            )
            raise ConnectionError("simulated_response_lost_after_server_commit")

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            facade = _CommitThenLoseResponseFacade()

            # 1) 1차 워커: A19 서버 커밋 성공 후 응답 유실로 크래시
            w1 = AutoHealingWorker(
                worker_id="d3-worker-1",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                service=facade,
                checkpoint_store=WorkerCheckpointStore(redis, key_prefix=ckpt_prefix),
            )
            r1 = await w1.process_one_incident()
            assert r1.status == "failed_released"
            assert facade.committed_receipt is not None
            assert calls == {"diagnosis": 1, "recovery": 1}

            # 2) Redis 완전 유실(FLUSHDB) + 재선점 가능 상태
            await redis.flushdb()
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

            # 3) 2차 워커(재시작, 빈 메모리·빈 Redis):
            #    1차 방어선(claim_incident_for_agent가 기제출 사건 제외 -> idle) 또는
            #    2차 방어선(_find_db_existing_plan -> already_submitted_in_db)으로 중복 판단·중복 제출 0건!
            w2 = AutoHealingWorker(
                worker_id="d3-worker-2",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                service=W48HealingServiceFacade(),
                checkpoint_store=WorkerCheckpointStore(redis, key_prefix=ckpt_prefix),
            )
            r2 = await w2.process_one_incident()
            assert r2.status in ("idle", "already_submitted_in_db")
            # 모델 재호출 0회, 계획·예약 중복 0건
            assert calls == {"diagnosis": 1, "recovery": 1}
            cnt = _incident_counts(engine, incident_id)
            assert cnt["recovery_plans"] == 1
            assert cnt["recovery_reservations"] == 1
            # 커밋된 예약은 R2 실행 루프가 정상 인계해 적용 가능
            execs = await w2.process_pending_reservations()
            assert any(e.attempt_id == facade.committed_receipt["attempt_id"] and e.status == "applied" for e in execs)

    asyncio.run(_run())


def test_step5_r1_multi_worker_case_c_reconcile_after_repeated_redis_flush(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """[R1] Redis 반복 유실 후 다중 워커가 동시에 `reconcile_startup()`을 실행해도 단일 활성 토글로 멱등 복원된다."""
    incident_id, _ = _create_live_overload_incident(minutes_ago=140)
    calls = {"diagnosis": 0, "recovery": 0}
    diag_judge, rec_judge = _make_fixed_judges(calls)
    active_key = f"policy:route:active:step5:r1:{uuid4().hex[:8]}"
    prefix = f"r2:step5:r1:{uuid4().hex[:8]}:"

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            w1 = AutoHealingWorker(
                worker_id="r1-worker-1",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                active_key=active_key,
                key_prefix=prefix,
            )
            inc = await w1.process_one_incident()
            assert inc.status == "submitted" and inc.attempt_id is not None
            execs = await w1.process_pending_reservations()
            applied_exec = [e for e in execs if e.status == "applied"]
            assert len(applied_exec) == 1
            applied_attempt_id = applied_exec[0].attempt_id

            # 1차 Redis FLUSHDB → 다중 워커 동시 reconcile_startup()
            await redis.flushdb()
            w2 = AutoHealingWorker(
                worker_id="r1-worker-2",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                active_key=active_key,
                key_prefix=prefix,
            )
            w3 = AutoHealingWorker(
                worker_id="r1-worker-3",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                active_key=active_key,
                key_prefix=prefix,
            )
            outcomes = await asyncio.gather(w2.reconcile_startup(), w3.reconcile_startup())
            assert all(
                o in ("restored_missing_toggle", "in_sync", "already_in_sync", "adopted_existing_toggle")
                for o in outcomes
            ), outcomes
            toggle = await get_active_r2_toggle(redis, active_key=active_key)
            assert toggle is not None and toggle.attempt_id == applied_attempt_id

            # 2차 Redis 재유실 → 재복원 멱등 확인
            await redis.flushdb()
            outcome2 = await w2.reconcile_startup()
            assert outcome2 == "restored_missing_toggle"
            toggle2 = await get_active_r2_toggle(redis, active_key=active_key)
            assert toggle2 is not None and toggle2.attempt_id == applied_attempt_id

    asyncio.run(_run())
