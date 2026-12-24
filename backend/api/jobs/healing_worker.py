"""전용 Auto-Healing Worker (사건 선점·갱신 → Diagnosis/Recovery → A19 자동 제출 → R2 실행 → 재검증·원복·종료).

다영님 최종 인계 계약(`Docs/Step 4/evidence/Healing_Worker_어댑터_최종인계.md`) 준수 사항:
1. `claim_token`, 서비스 신원(`submitted_by`), 멱등 키(`idempotency_key`)는 워커만 보유하며
   Agent 입력·반환값·모델에 절대 전달하지 않는다.
2. `persist_run` 콜백에서 선점 상실(`409`)이 발생하면 어댑터는 일반 실패 사유 `agent_run_save_failed`만
   반환하므로, 워커의 콜백 래퍼가 원래 `ApiError(409)`를 직접 감지해 작업을 즉시 중단한다.
3. 갱신 루프는 `lease_expires_at == hold_until` 상한 도달 시 추가 갱신을 종료하며,
   상한 도달 예고와 실제 만료를 구분하고 실제 만료 이후에는 저장·제출을 즉시 중단한다.
4. 만료·재선점·해제로 409를 받은 작업은 저장·제출을 중단하되, 다른 선점자의 작업은 해제하지 않는다.
5. 같은 선점 내 일시 오류나 프로세스 재시작 뒤에도 기존 판단·실행 ID(`agent_run_id`)·
   `diagnosis_record`·`idempotency_key`를 체크포인트에서 복원해 재사용한다(모델 재호출·중복 제출 방지).
6. HTTP와 워커는 같은 W48 정책을 사용한다. 워커의 판단·R2 실행 한도는 동일한 정책 설정에서 가져온다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import signal
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text

from agents.healing_model import generate_diagnosis, generate_recovery
from agents.healing_worker_adapter import prepare_healing_job
from api.errors import ApiError
from api.healing.b1 import prepare_b1_candidate
from api.healing.policy import (
    DEFAULT_R2_MAX_CONCURRENCY,
    DEFAULT_R2_QUEUE_MAX,
    W48RecoveryPolicy,
)
from api.healing.r2_execution import R2ExecutionReceipt, R2RecoveryCoordinator, R2ValidationStepReceipt
from api.healing.r2_runtime import (
    ACTIVE_ACTION_KEY,
    DEFAULT_QUEUE_TIMEOUT_S,
    R2_KEY_PREFIX,
    get_r2_toggle_record,
    reconcile_r2_with_db_state,
)
from api.healing.validation import (
    RECOVERY_SUSTAIN_SECONDS,
    evaluate_deferred_incident_recovery,
)
from api.schemas.healing import MetricsQuery
from api.schemas.healing import RecoveryPlanInput
from api.repositories import healing as healing_store
from api.services import healing as healing_module

logger = logging.getLogger(__name__)

DEFAULT_WORKER_SERVICE_IDENTITY = UUID("00000000-0000-4000-8000-00000000a190")
CHECKPOINT_KEY_PREFIX = "healing:worker:checkpoint:"
DEFAULT_CLAIM_LEASE = timedelta(seconds=300)
DEFAULT_CLAIM_MAX_HOLD = timedelta(minutes=10)
DEFAULT_FAILURE_DOMAINS: tuple[str, ...] = ("internal_route",)


def _utc(dt: datetime | None = None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        raise ValueError("시간대(timezone)가 포함된 datetime이 필요합니다.")
    return dt.astimezone(timezone.utc)


def deterministic_idempotency_key(incident_id: str, recovery_agent_run_id: str) -> UUID:
    """동일 사건·동일 Recovery 실행에 대해 재시작 뒤에도 같은 멱등 키를 생성한다."""
    return uuid5(NAMESPACE_URL, f"noldaga:healing:a19:{incident_id}:{recovery_agent_run_id}")


class ClaimLostError(RuntimeError):
    """선점 만료·상실(409)로 인해 현재 워커가 즉시 작업을 중단해야 함을 알리는 예외."""

    def __init__(self, message: str, *, original_error: ApiError | None = None) -> None:
        super().__init__(message)
        self.original_error = original_error


class W48HealingServiceFacade:
    """`W48RecoveryPolicy`를 주입한 내부 Healing 서비스 파사드.

    HTTP와 동일한 W48 정책을 사용하며, 워커의 조치 실행 설정과 같은 한도를 주입한다.
    """

    def __init__(
        self,
        *,
        policy: W48RecoveryPolicy | None = None,
        service_module: Any = healing_module,
    ) -> None:
        self._module = service_module
        self.policy = policy or W48RecoveryPolicy()
        self.healing_service = service_module.HealingService(self.policy)

    def allowed_actions(self, incident_id: str) -> Any:
        return self.healing_service.allowed_actions(incident_id)

    def claim_reservation(self, attempt_id: str) -> dict | None:
        return self.healing_service.claim_reservation(attempt_id)

    def submit_agent_plan(
        self,
        incident_id: str,
        plan: RecoveryPlanInput | dict,
        *,
        agent_run_id: str,
        submitted_by: UUID,
        idempotency_key: UUID,
        request_id: str,
        claim_token: str | None = None,
    ) -> dict:
        self._module._validate_agent_run_id(agent_run_id)
        if not isinstance(submitted_by, UUID):
            raise ApiError(422, "VALIDATION_ERROR", "자동 제출의 서비스 신원 UUID를 전달해 주세요.")
        if not isinstance(idempotency_key, UUID):
            raise ApiError(422, "VALIDATION_ERROR", "자동 제출의 멱등 키 UUID를 전달해 주세요.")
        validated = RecoveryPlanInput.model_validate(plan)
        return self.healing_service.submit_plan(
            incident_id,
            validated,
            agent_run_id=agent_run_id,
            submitted_by=submitted_by,
            idempotency_key=idempotency_key,
            request_id=request_id,
            claim_token=claim_token,
        )

    def submit_rule_plan(self, incident_id: str, plan: RecoveryPlanInput | dict, *,
                         submitted_by: UUID, idempotency_key: UUID, request_id: str,
                         claim_token: str) -> dict:
        """Record B1 as rule_policy, without inventing a Recovery Agent run."""
        return self.healing_service.submit_plan(
            incident_id, RecoveryPlanInput.model_validate(plan),
            submitted_by=submitted_by, idempotency_key=idempotency_key,
            request_id=request_id, claim_token=claim_token,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._module, name)


class WorkerCheckpointStore:
    """프로세스 재시작·일시 오류 시 기존 판단·실행 ID·멱등 키를 보존하는 Redis 체크포인트 저장소."""

    def __init__(
        self,
        redis: Redis | None,
        *,
        key_prefix: str = CHECKPOINT_KEY_PREFIX,
        ttl_seconds: int = 1800,
    ) -> None:
        self.redis = redis
        self.key_prefix = key_prefix
        self.ttl_seconds = ttl_seconds
        self._memory: dict[str, dict[str, Any]] = {}

    def _key(self, incident_id: str) -> str:
        return f"{self.key_prefix}{incident_id}"

    async def load(self, incident_id: str) -> dict[str, Any] | None:
        if self.redis is not None:
            try:
                raw = await self.redis.get(self._key(incident_id))
                if raw is not None:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        return data
            except (RedisError, ValueError):
                logger.warning("healing worker checkpoint load failed for %s", incident_id, exc_info=True)
        cached = self._memory.get(incident_id)
        return dict(cached) if cached is not None else None

    async def save(self, incident_id: str, payload: Mapping[str, Any]) -> None:
        data = dict(payload)
        self._memory[incident_id] = data
        if self.redis is not None:
            try:
                await self.redis.set(
                    self._key(incident_id),
                    json.dumps(data, ensure_ascii=False),
                    ex=self.ttl_seconds,
                )
            except RedisError:
                logger.warning("healing worker checkpoint save failed for %s", incident_id, exc_info=True)

    async def delete(self, incident_id: str) -> None:
        self._memory.pop(incident_id, None)
        if self.redis is not None:
            try:
                await self.redis.delete(self._key(incident_id))
            except RedisError:
                pass


class _ClaimGuard:
    """단일 사건 선점의 갱신·`hold_until` 상한·실제 만료·409 감지를 관리한다."""

    def __init__(
        self,
        *,
        incident_id: str,
        claim_token: str,
        claimed_at: datetime | None = None,
        lease_expires_at: datetime,
        hold_until: datetime | None,
        service: Any,
        lease: timedelta,
        clock: Callable[[], datetime],
        renew_interval_s: float | None = None,
    ) -> None:
        self.incident_id = incident_id
        self.claim_token = claim_token
        self.claimed_at = _utc(claimed_at) if claimed_at is not None else _utc(clock())
        self.lease_expires_at = _utc(lease_expires_at)
        self.hold_until = _utc(hold_until) if hold_until is not None else None
        self.service = service
        self.lease = lease
        self._clock = clock
        self.renew_interval_s = (
            renew_interval_s
            if renew_interval_s is not None
            else max(1.0, min(self.lease.total_seconds() * 0.5, 60.0))
        )
        self.lost_error: ApiError | None = None
        self.hold_limit_reached: bool = (
            self.hold_until is not None and self.lease_expires_at >= self.hold_until
        )
        self.stop_event = asyncio.Event()
        self.cancelled_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def record_claim_lost(self, exc: ApiError) -> None:
        if self.lost_error is None:
            self.lost_error = exc
        self.cancelled_event.set()
        self.stop_event.set()

    def ensure_active(self) -> None:
        if self.lost_error is not None:
            raise ClaimLostError("선점 상실(409) 감지", original_error=self.lost_error)
        if self.cancelled_event.is_set():
            raise ClaimLostError("선점이 취소되었습니다.")
        now = _utc(self._clock())
        if now >= self.lease_expires_at:
            self.cancelled_event.set()
            raise ClaimLostError(f"선점 만료 시각({self.lease_expires_at.isoformat()}) 경과")
        if self.hold_until is not None and now >= self.hold_until:
            self.hold_limit_reached = True
            self.cancelled_event.set()
            raise ClaimLostError(f"선점 총 유지 상한({self.hold_until.isoformat()}) 경과")

    def start_renewal(self) -> None:
        if self.hold_limit_reached or self._task is not None:
            return
        self._task = asyncio.create_task(self._renew_loop())

    async def stop_renewal(self) -> None:
        self.stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _renew_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=self.renew_interval_s)
                break
            except asyncio.TimeoutError:
                pass

            # 상한 도달 예고: lease_expires_at == hold_until이면 추가 갱신 종료
            if self.hold_until is not None and self.lease_expires_at >= self.hold_until:
                self.hold_limit_reached = True
                break

            now = _utc(self._clock())
            if now >= self.lease_expires_at:
                self.cancelled_event.set()
                break

            try:
                renewed = await asyncio.to_thread(
                    self.service.renew_incident_claim,
                    self.incident_id,
                    self.claim_token,
                    lease=self.lease,
                )
            except ApiError as exc:
                if exc.status == 409:
                    self.record_claim_lost(exc)
                    break
                logger.warning("claim renew transient error for %s: %s", self.incident_id, exc)
                continue

            if renewed and renewed.get("lease_expires_at") is not None:
                self.lease_expires_at = _utc(renewed["lease_expires_at"])
            if renewed and renewed.get("hold_until") is not None:
                self.hold_until = _utc(renewed["hold_until"])
            if self.hold_until is not None and self.lease_expires_at >= self.hold_until:
                self.hold_limit_reached = True
                break


@dataclass(frozen=True, slots=True)
class IncidentCycleReceipt:
    status: Literal[
        "idle",
        "submitted",
        "already_submitted_in_db",
        "no_candidate",
        "insufficient_sample",
        "diagnosis_inconclusive",
        "diagnosis_timeout",
        "policy_rejected",
        "rule_submitted",
        "claim_lost_409",
        "duplicate_rejected",
        "claim_expired",
        "diagnosis_missing_for_candidate",
        "failed_released",
    ]
    incident_id: str | None = None
    attempt_id: str | None = None
    agent_run_id: str | None = None
    idempotency_key: str | None = None
    reused_checkpoint: bool = False
    hold_limit_reached: bool = False
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerTickReceipt:
    incident: IncidentCycleReceipt
    executions: tuple[R2ExecutionReceipt, ...]
    validations: tuple[R2ValidationStepReceipt, ...]


class AutoHealingWorker:
    """사건 선점·갱신 → Diagnosis/Recovery → A19 자동 제출 → R2 실행 → 5분 재검증·원복·종료 전용 워커."""

    def __init__(
        self,
        *,
        worker_id: str,
        redis: Redis,
        diagnosis_judge: Callable[[dict[str, Any]], dict[str, Any]],
        recovery_judge: Callable[[dict[str, Any]], dict[str, Any]],
        decision_mode: Literal["agent", "b1"] = "agent",
        allow_b1_fallback: bool = False,
        service: Any | None = None,
        service_identity: UUID = DEFAULT_WORKER_SERVICE_IDENTITY,
        checkpoint_store: WorkerCheckpointStore | None = None,
        coordinator: R2RecoveryCoordinator | None = None,
        failure_domains: Sequence[str] = DEFAULT_FAILURE_DOMAINS,
        claim_lease: timedelta = DEFAULT_CLAIM_LEASE,
        claim_max_hold: timedelta = DEFAULT_CLAIM_MAX_HOLD,
        claim_max_attempts: int = 3,
        renew_interval_s: float | None = None,
        max_concurrency: int = DEFAULT_R2_MAX_CONCURRENCY,
        queue_max: int = DEFAULT_R2_QUEUE_MAX,
        queue_timeout_s: float = DEFAULT_QUEUE_TIMEOUT_S,
        sustain_seconds: int = RECOVERY_SUSTAIN_SECONDS,
        active_key: str = ACTIVE_ACTION_KEY,
        key_prefix: str = R2_KEY_PREFIX,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.worker_id = worker_id
        self.redis = redis
        self.diagnosis_judge = diagnosis_judge
        self.recovery_judge = recovery_judge
        self.decision_mode = decision_mode
        self.allow_b1_fallback = allow_b1_fallback
        self.service = service or W48HealingServiceFacade(
            policy=W48RecoveryPolicy(max_concurrency=max_concurrency, queue_max=queue_max)
        )
        self.service_identity = service_identity
        self.checkpoint_store = checkpoint_store or WorkerCheckpointStore(redis)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.coordinator = coordinator or R2RecoveryCoordinator(
            redis,
            healing_service=getattr(self.service, "healing_service", None),
            service_module=self.service,
            max_concurrency=max_concurrency,
            queue_max=queue_max,
            queue_timeout_s=queue_timeout_s,
            sustain_seconds=sustain_seconds,
            active_key=active_key,
            key_prefix=key_prefix,
            clock=self._clock,
        )
        self.failure_domains = tuple(failure_domains)
        self.claim_lease = claim_lease
        self.claim_max_hold = claim_max_hold
        self.claim_max_attempts = claim_max_attempts
        self.renew_interval_s = renew_interval_s
        self.active_key = active_key
        self.key_prefix = key_prefix
        self._tracked_applied_attempts: set[str] = set()
        self._tracked_f1_attempts: dict[str, str] = {}

    async def execute_f1_trial_action(
        self,
        incident: Mapping[str, Any],
        simulation: Mapping[str, Any] | None,
        action: str,
        *,
        ttl_s: int = 180,
    ) -> dict[str, Any]:
        """Execute ONLY trial-scoped valid_cache_serve for verified F-1 incidents.

        Double-guards against any global R2/route recovery action at the executor layer.
        """
        from api.healing.f1_trial_runtime import (
            F1_TRIAL_ACTION,
            activate_f1_trial_cache,
            f1_trial_enabled,
            is_f1_trial_incident,
        )

        if not f1_trial_enabled() or not is_f1_trial_incident(incident, simulation):
            raise RuntimeError("F-1 isolated trial precondition not satisfied.")
        if action != F1_TRIAL_ACTION:
            raise RuntimeError(
                f"F-1 isolated trial blocks global recovery action: {action}"
            )
        incident_id = str(incident["incident_id"])
        return await activate_f1_trial_cache(self.redis, incident_id, ttl_s=ttl_s)

    async def cleanup_f1_trial_action(self, incident_id: str) -> bool:
        """Deactivate trial-only F-1 Redis cache on completion, stop, or error."""
        from api.healing.f1_trial_runtime import deactivate_f1_trial_cache

        return await deactivate_f1_trial_cache(self.redis, incident_id)

    def _find_db_active_r2_attempt(self) -> dict[str, Any] | None:
        """Redis 완전 유실(Case C) 시 DB에 남아 있는 활성 R2 적용 시도를 조회한다."""
        store = getattr(self.service, "store", None)
        if store is None:
            return None
        with store.transaction(read_only=True) as db:
            row = db.execute(
                text(
                    "SELECT a.attempt_id, a.incident_id, a.action, a.action_enabled_at, "
                    "       a.action_disabled_at, p.stop_condition "
                    "FROM public.recovery_attempts a "
                    "JOIN public.recovery_plans p ON p.plan_id = a.plan_id "
                    "WHERE a.action = 'bounded_queue_adjust' "
                    "  AND a.action_enabled_at IS NOT NULL "
                    "  AND a.action_disabled_at IS NULL "
                    "  AND a.validation_result = 'pending' "
                    "ORDER BY a.action_enabled_at DESC "
                    "LIMIT 1"
                )
            ).mappings().first()
            return dict(row) if row is not None else None

    def _find_db_pending_r2_attempt_ids(self) -> list[str]:
        """Find applied attempts awaiting validation, including expired Redis toggles."""
        store = getattr(self.service, "store", None)
        if store is None:
            return []
        with store.transaction(read_only=True) as db:
            rows = db.execute(text(
                "SELECT a.attempt_id FROM public.recovery_attempts a "
                "JOIN public.incident_logs i ON i.incident_id = a.incident_id "
                "WHERE a.action = 'bounded_queue_adjust' "
                "AND a.action_enabled_at IS NOT NULL "
                "AND a.validation_result = 'pending' AND i.status <> 'closed' "
                "ORDER BY a.action_enabled_at, a.attempt_id LIMIT 100"
            )).scalars().all()
            return [str(value) for value in rows]

    async def reconcile_startup(self) -> str | None:
        """워커 부팅·재시작 시 Redis 활성 토글과 DB 예약 상태를 정합성 복구한다(Case A/B/C)."""
        now = _utc(self._clock())
        try:
            record = await get_r2_toggle_record(self.redis, now=now, active_key=self.active_key)
        except RedisError:
            logger.warning("startup reconcile skipped: redis unavailable", exc_info=True)
            return None

        if record is None:
            # Case C: Redis 완전 유실(FLUSHDB/재기동) 시 DB 활성 적용 시도로 토글 복원
            try:
                db_active = await asyncio.to_thread(self._find_db_active_r2_attempt)
            except Exception:
                logger.warning("startup DB active attempt lookup failed", exc_info=True)
                return None
            if db_active is None:
                return "no_active_toggle"
            reconciled = await reconcile_r2_with_db_state(
                self.redis,
                db_active_attempt=db_active,
                max_concurrency=self.coordinator.max_concurrency,
                queue_max=self.coordinator.queue_max,
                queue_timeout_s=self.coordinator.queue_timeout_s,
                now=now,
                active_key=self.active_key,
                key_prefix=self.key_prefix,
            )
            # Expiry removes the Redis view, but DB validation/rollback is still due.
            self._tracked_applied_attempts.add(str(db_active["attempt_id"]))
            return reconciled.outcome

        attempt_id = record.state.attempt_id
        try:
            reservation = await asyncio.to_thread(self.service.get_reservation, attempt_id)
            detail = await asyncio.to_thread(self.service.incident_detail, str(reservation["incident_id"]))
            attempt_row = next(
                (item for item in detail.recovery_attempts if item["attempt_id"] == attempt_id),
                None,
            )
            db_active = (
                {**attempt_row, "stop_condition": reservation.get("stop_condition")}
                if attempt_row is not None and attempt_row.get("action_disabled_at") is None
                else None
            )
        except ApiError:
            # A failed DB read is not evidence that the Redis toggle is orphaned.
            logger.warning("startup reservation lookup failed; preserving Redis toggle", exc_info=True)
            return None

        reconciled = await reconcile_r2_with_db_state(
            self.redis,
            db_active_attempt=db_active,
            claimed_reservation=(reservation if reservation["status"] == "claimed" and db_active is None else None),
            max_concurrency=self.coordinator.max_concurrency,
            queue_max=self.coordinator.queue_max,
            queue_timeout_s=self.coordinator.queue_timeout_s,
            now=now,
            active_key=self.active_key,
            key_prefix=self.key_prefix,
        )
        if db_active is not None:
            self._tracked_applied_attempts.add(attempt_id)
        return reconciled.outcome

    async def process_one_incident(self) -> IncidentCycleReceipt:
        """미처리 사건 1건을 원자적 선점해 판단·진단 저장·A19 자동 제출까지 수행한다."""
        claim = await asyncio.to_thread(
            self.service.claim_incident_for_agent,
            self.worker_id,
            lease=self.claim_lease,
            failure_domains=self.failure_domains,
            max_attempts=self.claim_max_attempts,
            max_hold=self.claim_max_hold,
        )
        if claim is None:
            return IncidentCycleReceipt(status="idle")

        incident_id = str(claim["incident_id"])
        claim_token = str(claim["claim_token"])
        guard = _ClaimGuard(
            incident_id=incident_id,
            claim_token=claim_token,
            claimed_at=claim.get("claimed_at"),
            lease_expires_at=claim["lease_expires_at"],
            hold_until=claim.get("hold_until"),
            service=self.service,
            lease=self.claim_lease,
            clock=self._clock,
            renew_interval_s=self.renew_interval_s,
        )
        guard.start_renewal()

        try:
            return await self._run_claimed_incident(incident_id, claim_token, guard)
        except ClaimLostError as exc:
            # 선점 상실(409) 또는 실제 만료: 다른 선점자의 작업은 해제하지 않고 즉시 중단
            status: Literal["claim_lost_409", "claim_expired"] = (
                "claim_lost_409" if exc.original_error is not None else "claim_expired"
            )
            return IncidentCycleReceipt(
                status=status,
                incident_id=incident_id,
                hold_limit_reached=guard.hold_limit_reached,
                detail=str(exc),
            )
        except ApiError as exc:
            if exc.status == 409:
                if exc.code in {"DUPLICATE_PLAN", "AGENT_RUN_ALREADY_SUBMITTED"}:
                    logger.info("Recovery duplicate rejected for %s: %s", incident_id, exc.code)
                    try:
                        await asyncio.to_thread(
                            self.service.release_incident_claim, incident_id, claim_token,
                            reason=f"duplicate_rejected:{exc.code}",
                        )
                    except ApiError as release_error:
                        if release_error.status != 409:
                            raise
                        guard.record_claim_lost(release_error)
                        return IncidentCycleReceipt(status="claim_lost_409", incident_id=incident_id,
                                                    detail=f"{exc.code}; {release_error.code}: {release_error.message}")
                    return IncidentCycleReceipt(status="duplicate_rejected", incident_id=incident_id,
                                                detail=exc.code)
                if exc.code in {"POLICY_LIMIT_EXCEEDED", "POLICY_CHANGED", "ACTIVE_PLAN"}:
                    await self._safe_release_claim(incident_id, claim_token, reason=f"policy_rejected:{exc.code}")
                    return IncidentCycleReceipt(status="policy_rejected", incident_id=incident_id,
                                                detail=exc.code)
                guard.record_claim_lost(exc)
                return IncidentCycleReceipt(
                    status="claim_lost_409",
                    incident_id=incident_id,
                    hold_limit_reached=guard.hold_limit_reached,
                    detail=f"{exc.code}: {exc.message}",
                )
            if exc.code in {"ACTION_NOT_ALLOWED", "EVIDENCE_REQUIRED"}:
                await self._safe_release_claim(incident_id, claim_token, reason=f"policy_rejected:{exc.code}")
                return IncidentCycleReceipt(status="policy_rejected", incident_id=incident_id,
                                            detail=exc.code)
            await self._safe_release_claim(incident_id, claim_token, reason=f"worker_api_error:{exc.code}")
            return IncidentCycleReceipt(
                status="failed_released",
                incident_id=incident_id,
                hold_limit_reached=guard.hold_limit_reached,
                detail=f"{exc.code}: {exc.message}",
            )
        except Exception as exc:
            await self._safe_release_claim(incident_id, claim_token, reason=f"worker_error:{type(exc).__name__}")
            return IncidentCycleReceipt(
                status="failed_released",
                incident_id=incident_id,
                hold_limit_reached=guard.hold_limit_reached,
                detail=str(exc),
            )
        finally:
            await guard.stop_renewal()

    async def _safe_release_claim(self, incident_id: str, claim_token: str, *, reason: str) -> None:
        try:
            await asyncio.to_thread(
                self.service.release_incident_claim,
                incident_id,
                claim_token,
                reason=reason,
            )
        except ApiError:
            # 이미 만료/재선점된 경우(409 등)는 조용히 무시해 타 워커 선점을 건드리지 않음
            pass

    def _find_db_existing_plan(self, incident_id: str) -> dict[str, Any] | None:
        """[D3] Redis 유실 + 워커 재시작 시 DB에 이미 커밋된 A19 계획·예약을 조회해 중복 판단·중복 제출을 차단한다."""
        store = getattr(self.service, "store", None)
        if store is None:
            return None
        with store.transaction(read_only=True) as db:
            row = db.execute(
                text(
                    "SELECT p.plan_id, p.agent_run_id, p.idempotency_key, r.attempt_id, r.status AS reservation_status "
                    "FROM public.recovery_plans p "
                    "LEFT JOIN public.recovery_reservations r ON r.plan_id = p.plan_id "
                    "WHERE p.incident_id = :iid "
                    "ORDER BY p.created_at DESC "
                    "LIMIT 1"
                ),
                {"iid": incident_id},
            ).mappings().first()
            return dict(row) if row is not None else None

    async def _run_claimed_incident(
        self,
        incident_id: str,
        claim_token: str,
        guard: _ClaimGuard,
    ) -> IncidentCycleReceipt:
        checkpoint = await self.checkpoint_store.load(incident_id)
        reused_checkpoint = False
        no_candidate_reason: str | None = None
        diagnosis_timed_out = False

        # [D3] Redis 체크포인트가 유실(FLUSHDB/재기동)되었더라도 DB에 이미 커밋된 계획·예약이 있으면
        # 모델을 재호출하거나 새 멱등 키로 중복 제출하지 않고 기존 DB 결정을 그대로 채택한다.
        if checkpoint is None:
            existing_plan = await asyncio.to_thread(self._find_db_existing_plan, incident_id)
            if existing_plan is not None:
                return IncidentCycleReceipt(
                    status="already_submitted_in_db",
                    incident_id=incident_id,
                    attempt_id=str(existing_plan["attempt_id"]) if existing_plan.get("attempt_id") else None,
                    agent_run_id=str(existing_plan["agent_run_id"]) if existing_plan.get("agent_run_id") else None,
                    idempotency_key=str(existing_plan["idempotency_key"]) if existing_plan.get("idempotency_key") else None,
                    reused_checkpoint=True,
                    hold_limit_reached=guard.hold_limit_reached,
                    detail="recovered_from_db_recovery_plans",
                )

        if self.decision_mode == "b1":
            if checkpoint is not None:
                await self._safe_release_claim(incident_id, claim_token,
                                               reason="b1_deferred:foreign_checkpoint")
                return IncidentCycleReceipt(status="policy_rejected", incident_id=incident_id,
                                            detail="foreign_checkpoint")
            return await self._submit_b1(incident_id, claim_token, guard)

        if checkpoint is not None and (
            checkpoint.get("submission_candidate") is not None or checkpoint.get("diagnosis_record") is not None
        ):
            reused_checkpoint = True
            diagnosis_record = checkpoint.get("diagnosis_record")
            diagnosis_saved = bool(checkpoint.get("diagnosis_saved", False))
            candidate = checkpoint.get("submission_candidate")
            idempotency_key_str = checkpoint.get("idempotency_key")
            request_id = checkpoint.get("request_id")
        else:
            guard.ensure_active()

            def guarded_persist_run(record: Mapping[str, Any]) -> dict[str, Any]:
                guard.ensure_active()
                try:
                    return self.service.record_agent_run(record, claim_token=claim_token)
                except ApiError as exc:
                    if exc.status == 409:
                        guard.record_claim_lost(exc)
                    raise

            job = await asyncio.to_thread(
                prepare_healing_job,
                incident_id,
                service=self.service,
                diagnosis_judge=self.diagnosis_judge,
                recovery_judge=self.recovery_judge,
                persist_run=guarded_persist_run,
            )

            # 어댑터는 persist_run의 409를 agent_run_save_failed로 일반화하므로 원래 409를 직접 확인
            if guard.lost_error is not None:
                raise ClaimLostError("persist_run 중 선점 상실(409)", original_error=guard.lost_error)

            diagnosis_record = job.get("diagnosis_record")
            no_candidate_reason = job.get("reason")
            diagnosis_timed_out = any(
                run.get("agent_name") == "diagnosis" and run.get("status") == "timeout"
                for run in job.get("agent_runs", ())
            )
            diagnosis_saved = False
            candidate = job.get("submission_candidate")
            idempotency_key_str = None
            request_id = None
            if candidate is not None:
                run_id = str(candidate["agent_run_id"])
                idempotency_key_str = str(deterministic_idempotency_key(incident_id, run_id))
                request_id = f"hw_{incident_id}_{run_id}"

            if diagnosis_record is not None or candidate is not None:
                await self.checkpoint_store.save(
                    incident_id,
                    {
                        "incident_id": incident_id,
                        "diagnosis_record": diagnosis_record,
                        "diagnosis_saved": diagnosis_saved,
                        "submission_candidate": candidate,
                        "idempotency_key": idempotency_key_str,
                        "request_id": request_id,
                        "submitted": False,
                    },
                )

        # 1) 진단 저장 게이트 (예외 시 A19 제출로 절대 넘어가지 않음)
        if diagnosis_record is not None and not diagnosis_saved:
            guard.ensure_active()
            await asyncio.to_thread(
                self.service.record_diagnosis,
                **diagnosis_record,
                claim_token=claim_token,
            )
            diagnosis_saved = True
            await self.checkpoint_store.save(
                incident_id,
                {
                    "incident_id": incident_id,
                    "diagnosis_record": diagnosis_record,
                    "diagnosis_saved": True,
                    "submission_candidate": candidate,
                    "idempotency_key": idempotency_key_str,
                    "request_id": request_id,
                    "submitted": False,
                },
            )

        # 2) 제출 후보가 없으면 정상 종료
        if candidate is None:
            await self.checkpoint_store.delete(incident_id)
            reason = no_candidate_reason
            if (self.allow_b1_fallback and reason in {
                "judge_unavailable", "invalid_judgment", "invalid_or_forbidden_action",
                "unsupported_cause",
            }):
                if (_utc(self._clock()) - guard.claimed_at).total_seconds() >= 300:
                    await self._safe_release_claim(incident_id, claim_token, reason="agent_deferred:time_budget")
                    return IncidentCycleReceipt(status="no_candidate", incident_id=incident_id,
                                                detail="b1_fallback_time_budget_exhausted")
                return await self._submit_b1(incident_id, claim_token, guard)
            await self._safe_release_claim(incident_id, claim_token, reason="agent_deferred:no_candidate")
            status = ("diagnosis_timeout" if diagnosis_timed_out else
                      "insufficient_sample" if reason == "insufficient_sample" else
                      "diagnosis_inconclusive" if reason == "invalid_observation" else
                      "policy_rejected" if reason in {"a18_recheck_rejected", "policy_refresh_unavailable"} else
                      "no_candidate")
            return IncidentCycleReceipt(
                status=status,
                incident_id=incident_id,
                reused_checkpoint=reused_checkpoint,
                hold_limit_reached=guard.hold_limit_reached,
                detail=reason,
            )

        # 진단이 필요한 후보인데 diagnosis_record가 없으면 제출하지 않음
        if diagnosis_record is None:
            await self.checkpoint_store.delete(incident_id)
            await self._safe_release_claim(incident_id, claim_token, reason="agent_deferred:missing_diagnosis")
            return IncidentCycleReceipt(
                status="diagnosis_missing_for_candidate",
                incident_id=incident_id,
                reused_checkpoint=reused_checkpoint,
                hold_limit_reached=guard.hold_limit_reached,
            )

        # 3) A19 자동 제출 (같은 Recovery ID·본문·멱등 키 유지)
        guard.ensure_active()
        agent_run_id = str(candidate["agent_run_id"])
        idem_uuid = (
            UUID(idempotency_key_str)
            if idempotency_key_str
            else deterministic_idempotency_key(incident_id, agent_run_id)
        )
        req_id = request_id or f"hw_{incident_id}_{agent_run_id}"

        receipt = await asyncio.to_thread(
            self.service.submit_agent_plan,
            str(candidate["incident_id"]),
            candidate["body"],
            agent_run_id=agent_run_id,
            submitted_by=self.service_identity,
            idempotency_key=idem_uuid,
            request_id=req_id,
            claim_token=claim_token,
        )
        await self.checkpoint_store.delete(incident_id)

        return IncidentCycleReceipt(
            status="submitted",
            incident_id=incident_id,
            attempt_id=str(receipt["attempt_id"]) if receipt.get("attempt_id") else None,
            agent_run_id=agent_run_id,
            idempotency_key=str(idem_uuid),
            reused_checkpoint=reused_checkpoint,
            hold_limit_reached=guard.hold_limit_reached,
        )

    async def _submit_b1(self, incident_id: str, claim_token: str,
                         guard: _ClaimGuard) -> IncidentCycleReceipt:
        """Use the same claim and A19 gate, with a rule-owned plan and no Agent run."""
        guard.ensure_active()
        observation = await asyncio.to_thread(self.service.build_diagnosis_input, incident_id)
        if not isinstance(observation, dict):
            await self._safe_release_claim(incident_id, claim_token, reason="b1_deferred:insufficient_sample")
            return IncidentCycleReceipt(status="insufficient_sample", incident_id=incident_id,
                                        detail="insufficient_sample")
        initial = await asyncio.to_thread(self.service.allowed_actions, incident_id)
        current = await asyncio.to_thread(self.service.allowed_actions, incident_id)
        result = prepare_b1_candidate(
            observation, initial.model_dump(mode="json"), current.model_dump(mode="json"),
        )
        if result["decision"] != "candidate":
            await self._safe_release_claim(incident_id, claim_token,
                                           reason=f"b1_deferred:{result['reason']}")
            status = ("insufficient_sample" if result["reason"] == "insufficient_sample" else
                      "diagnosis_inconclusive" if result["reason"] == "insufficient_diagnosis" else
                      "policy_rejected")
            return IncidentCycleReceipt(status=status, incident_id=incident_id, detail=result["reason"])
        guard.ensure_active()
        key = uuid5(NAMESPACE_URL, f"noldaga:healing:b1:{incident_id}")
        receipt = await asyncio.to_thread(
            self.service.submit_rule_plan, incident_id, result["a19_body"],
            submitted_by=self.service_identity, idempotency_key=key,
            request_id=f"hw_b1_{incident_id}", claim_token=claim_token,
        )
        return IncidentCycleReceipt(
            status="rule_submitted", incident_id=incident_id,
            attempt_id=str(receipt["attempt_id"]) if receipt.get("attempt_id") else None,
            idempotency_key=str(key),
        )

    def _load_incident_and_simulation(self, incident_id: str) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
        getter = getattr(self.service, "get_incident", None)
        if callable(getter):
            incident_detail = getter(incident_id)
            simulation = (
                incident_detail.get("simulation")
                if isinstance(incident_detail, Mapping)
                else None
            )
            return incident_detail, simulation
        store = getattr(self.service, "store", None)
        if store is None:
            return None, None
        with store.transaction(read_only=True) as db:
            incident_detail = store.incident(db, incident_id)
            if not isinstance(incident_detail, Mapping):
                return None, None
            simulation = store.simulation(db, incident_detail.get("simulation_id"))
            return incident_detail, simulation

    async def process_pending_reservations(self, *, limit: int = 50) -> list[R2ExecutionReceipt]:
        """`reserved`/`claimed` 상태의 R2 예약 및 F-1 격리 시험 예약을 선점·적용·복구한다."""
        from api.healing.f1_trial_runtime import F1_TRIAL_ACTION, is_f1_trial_incident

        pending = await asyncio.to_thread(
            self.service.list_pending_reservations,
            statuses=("reserved", "claimed"),
            limit=limit,
        )
        receipts: list[R2ExecutionReceipt] = []
        for item in pending:
            action = item.get("action")
            attempt_id = str(item["attempt_id"])
            incident_id = str(item.get("incident_id") or "")
            if action == F1_TRIAL_ACTION:
                incident_detail, simulation = await asyncio.to_thread(
                    self._load_incident_and_simulation, incident_id
                )
                if not is_f1_trial_incident(incident_detail, simulation):
                    continue
                claim_fn = getattr(self.service, "claim_reservation", None) or self.service.healing_service.claim_reservation
                await asyncio.to_thread(claim_fn, attempt_id)
                await self.execute_f1_trial_action(
                    incident_detail, simulation, F1_TRIAL_ACTION, ttl_s=180
                )
                record_app = getattr(self.service, "record_application", None) or getattr(
                    getattr(self.service, "healing_service", None), "record_application", None
                )
                if callable(record_app):
                    await asyncio.to_thread(record_app, attempt_id, enabled_at=self._clock())
                self._tracked_f1_attempts[attempt_id] = incident_id
                receipts.append(
                    R2ExecutionReceipt(
                        attempt_id=attempt_id,
                        incident_id=incident_id,
                        status="applied",
                        detail="f1_trial_cache_activated",
                    )
                )
                continue
            if action != "bounded_queue_adjust":
                continue
            # Double-guard: never execute global R2 for an F-1 trial incident.
            incident_detail, simulation = await asyncio.to_thread(
                self._load_incident_and_simulation, incident_id
            )
            if is_f1_trial_incident(incident_detail, simulation):
                continue
            receipt = await self.coordinator.execute_reservation(attempt_id)
            receipts.append(receipt)
            if receipt.status in ("applied", "already_applied", "recovered_claimed_application"):
                self._tracked_applied_attempts.add(attempt_id)
        return receipts

    async def validate_active_attempts(
        self,
        *,
        attempt_ids: Sequence[str] | None = None,
        after_action_metrics: Sequence[Any] = (),
        evaluated_at: datetime | None = None,
        auto_close: bool = True,
    ) -> list[R2ValidationStepReceipt]:
        """적용된 R2 시도를 재검증하고 필요 시 선원복·검증 기록·사건 종료를 수행한다."""
        targets = set(attempt_ids) if attempt_ids is not None else set(self._tracked_applied_attempts)
        targets.update(await asyncio.to_thread(self._find_db_pending_r2_attempt_ids))
        # Finalize tracked F-1 isolated trial attempts once trial cache is deactivated.
        if self._tracked_f1_attempts:
            from api.healing.f1_trial_runtime import is_f1_trial_cache_active
            from api.services import healing as healing_svc

            now_at = evaluated_at or self._clock()
            for f1_attempt_id, f1_incident_id in list(self._tracked_f1_attempts.items()):
                if await is_f1_trial_cache_active(self.redis, f1_incident_id):
                    continue
                try:
                    await asyncio.to_thread(
                        healing_svc.record_validation,
                        f1_attempt_id,
                        validated_at=now_at,
                        result="improved",
                        stop_reason="improved",
                        after_metrics={"scope": "trial_f1_only"},
                    )
                    await asyncio.to_thread(
                        healing_svc.record_rollback,
                        f1_attempt_id,
                        disabled_at=now_at,
                        reason="F-1 격리 시험 종료로 시험 전용 캐시 해제",
                    )
                    await asyncio.to_thread(
                        healing_svc.close_incident,
                        f1_incident_id,
                        attempt_id=f1_attempt_id,
                        closed_at=now_at,
                        final_mode="normal_recovered",
                        offered_requests=30,
                        verified_route_count=30,
                        ui_data_mode="normal",
                    )
                finally:
                    self._tracked_f1_attempts.pop(f1_attempt_id, None)
        try:
            record = await get_r2_toggle_record(self.redis, now=_utc(self._clock()), active_key=self.active_key)
            if record is not None:
                targets.add(record.state.attempt_id)
        except RedisError:
            pass

        receipts: list[R2ValidationStepReceipt] = []
        for attempt_id in sorted(targets):
            receipt = await self.coordinator.validate_and_finalize(
                attempt_id,
                after_action_metrics=after_action_metrics,
                evaluated_at=evaluated_at,
                auto_close=auto_close,
            )
            receipts.append(receipt)
            if receipt.status != "pending":
                self._tracked_applied_attempts.discard(attempt_id)
        return receipts

    def _find_deferred_open_incidents(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """복구 조치 없이 보류되어 선점 해제된 open 사건을 조회한다(타 워커 선점·활성 조치 사건 제외)."""
        store = getattr(self.service, "store", None)
        if store is None:
            return []
        with store.transaction(read_only=True) as db:
            rows = db.execute(
                text(
                    "SELECT i.incident_id, i.failure_domain, i.detected_at, i.detection_rule, "
                    "       i.before_metrics, c.release_reason, c.fencing_seq, c.retry_not_before "
                    "FROM public.incident_logs i "
                    "JOIN public.incident_agent_claims c ON c.incident_id = i.incident_id "
                    "WHERE i.status IN ('open', 'diagnosing') "
                    "  AND i.failure_domain = 'internal_route' "
                    "  AND c.released_at IS NOT NULL "
                    "  AND (c.release_reason LIKE 'b1_deferred:%' OR c.release_reason LIKE 'agent_deferred:%') "
                    "  AND NOT EXISTS (SELECT 1 FROM public.recovery_attempts a WHERE a.incident_id = i.incident_id) "
                    "  AND NOT EXISTS (SELECT 1 FROM public.incident_outcomes o WHERE o.incident_id = i.incident_id) "
                    "  AND NOT EXISTS ("
                    "      SELECT 1 FROM public.recovery_reservations r "
                    "      WHERE r.incident_id = i.incident_id AND r.status IN ('reserved', 'claimed', 'applied')"
                    "  ) "
                    "ORDER BY i.detected_at ASC "
                    "LIMIT :lim"
                ),
                {"lim": limit},
            ).mappings().all()
            return [dict(row) for row in rows]

    def _close_deferred_incident_if_eligible(
        self,
        incident_id: str,
        *,
        closed_at: datetime,
        after_metrics: dict[str, Any],
        unresolved: bool = False,
    ) -> bool:
        """행 잠금 하에 타 워커 선점·조치가 없음을 재확인한 뒤 보류 사건을 자연 정상 복귀로 종료한다."""
        store = getattr(self.service, "store", None)
        if store is None:
            return False
        with store.transaction() as db:
            row = db.execute(
                text(
                    "SELECT i.status, i.detected_at, c.released_at, c.release_reason, "
                    "       c.lease_expires_at, c.fencing_seq, c.retry_not_before "
                    "FROM public.incident_logs i "
                    "JOIN public.incident_agent_claims c ON c.incident_id = i.incident_id "
                    "WHERE i.incident_id = :iid "
                    "FOR UPDATE OF i, c"
                ),
                {"iid": incident_id},
            ).mappings().first()
            if (
                row is None
                or row["status"] not in {"open", "diagnosing"}
                or row["released_at"] is None
                or not str(row["release_reason"] or "").startswith(("b1_deferred:", "agent_deferred:"))
                or (unresolved and (
                    not str(row["release_reason"]).startswith("agent_deferred:")
                    or int(row["fencing_seq"]) < self.claim_max_attempts
                    or row["retry_not_before"] is None
                    or _utc(row["retry_not_before"]) > closed_at
                ))
            ):
                return False
            has_activity = db.execute(
                text(
                    "SELECT 1 FROM public.recovery_attempts WHERE incident_id = :iid "
                    "UNION ALL "
                    "SELECT 1 FROM public.incident_outcomes WHERE incident_id = :iid "
                    "UNION ALL "
                    "SELECT 1 FROM public.recovery_reservations "
                    "WHERE incident_id = :iid AND status IN ('reserved', 'claimed', 'applied') "
                    "LIMIT 1"
                ),
                {"iid": incident_id},
            ).first()
            if has_activity is not None:
                return False
            offered = int(after_metrics.get("offered_requests") or 0)
            verified = min(int(after_metrics.get("valid_completed_count") or 0), offered)
            db.execute(
                text(
                    "INSERT INTO public.incident_outcomes "
                    "  (incident_id, final_mode, responder_type, ui_data_mode, "
                    "   verified_route_count, offered_requests, mttr_s, evidence_refs, closed_at) "
                    "VALUES (:iid, :mode, :responder, :ui_mode, "
                    "        :verified, :offered, NULL, CAST(:refs AS text[]), :closed_at)"
                ),
                {
                    "iid": incident_id,
                    "mode": "unresolved" if unresolved else "normal_recovered",
                    "responder": "agent" if str(row["release_reason"]).startswith("agent_deferred:") else "rule",
                    "ui_mode": "unavailable" if unresolved else "normal",
                    "verified": verified,
                    "offered": offered,
                    "refs": ["agent_deferred_attempts_exhausted" if unresolved else "natural_recovery_without_action"],
                    "closed_at": closed_at,
                },
            )
            healing_store.set_status(db, incident_id, "closed", closed_at)
            healing_store.append_event(
                db, incident_id, row["status"], "closed", closed_at,
                "rule_policy", None,
                "agent_deferred_attempts_exhausted" if unresolved else "natural_recovery_5m_without_action",
            )
            return True

    async def reconcile_deferred_incidents(
        self,
        *,
        evaluated_at: datetime | None = None,
        sustain_seconds: int = RECOVERY_SUSTAIN_SECONDS,
    ) -> list[str]:
        """STEP 5-11: 보류 사건에 대해 5분 연속 정상 복귀가 확인되면 조치 없이 자연 복귀 종료한다."""
        now = _utc(evaluated_at if evaluated_at is not None else self._clock())
        candidates = await asyncio.to_thread(self._find_deferred_open_incidents)
        closed_ids: list[str] = []
        for item in candidates:
            incident_id = str(item["incident_id"])
            detected_at = _utc(item["detected_at"])
            series_result = await asyncio.to_thread(
                self.service.route_metrics,
                MetricsQuery(
                    phase="live",
                    window="10s",
                    from_at=detected_at,
                    to_at=now,
                ),
            )
            outcome = evaluate_deferred_incident_recovery(
                series_result.series,
                since_at=detected_at,
                evaluated_at=now,
                detection_rule=item.get("detection_rule"),
                incident_before_metrics=item.get("before_metrics") if isinstance(item.get("before_metrics"), Mapping) else None,
                sustain_seconds=sustain_seconds,
            )
            if outcome.decision == "improved":
                closed = await asyncio.to_thread(
                    self._close_deferred_incident_if_eligible,
                    incident_id,
                    closed_at=now,
                    after_metrics=outcome.after_metrics,
                )
                if closed:
                    closed_ids.append(incident_id)
            elif (
                str(item["release_reason"]).startswith("agent_deferred:")
                and int(item["fencing_seq"]) >= self.claim_max_attempts
                and item["retry_not_before"] is not None
                and _utc(item["retry_not_before"]) <= now
            ):
                closed = await asyncio.to_thread(
                    self._close_deferred_incident_if_eligible,
                    incident_id,
                    closed_at=now,
                    after_metrics=outcome.after_metrics,
                    unresolved=True,
                )
                if closed:
                    closed_ids.append(incident_id)
        return closed_ids

    async def run_once(self) -> WorkerTickReceipt:
        """사건 선점·제출 → 예약 R2 적용 → 활성 조치 재검증/원복/종료 → 보류 사건 자연 복귀 종료 1회 사이클을 실행한다."""
        incident_receipt = await self.process_one_incident()
        executions = await self.process_pending_reservations()
        validations = await self.validate_active_attempts()
        await self.reconcile_deferred_incidents()
        return WorkerTickReceipt(
            incident=incident_receipt,
            executions=tuple(executions),
            validations=tuple(validations),
        )


def _default_offline_judges() -> tuple[Callable[[dict[str, Any]], dict[str, Any]], Callable[[dict[str, Any]], dict[str, Any]]]:
    """실제 LLM 호출 없이 규칙 기반으로 동작하는 안전 기본 판단기(환경변수 미설정 시)."""

    def diagnosis_judge(context: dict[str, Any]) -> dict[str, Any]:
        return {
            "cause": "capacity",
            "evidence_refs": [context["metric_id"]],
        }

    def recovery_judge(context: dict[str, Any]) -> dict[str, Any]:
        allowed_raw = context.get("allowed_actions") or context.get("allowed") or []
        if isinstance(allowed_raw, Mapping):
            allowed = list(allowed_raw.keys())
        else:
            allowed = [
                item if isinstance(item, str) else item.get("action")
                for item in allowed_raw
                if isinstance(item, (str, Mapping))
            ]
        action = "valid_cache_serve" if allowed == ["valid_cache_serve"] else "bounded_queue_adjust"
        return {
            "decision": "select",
            "action": action,
            "reason": (
                "F-1 격리 시험 허용 조건 충족에 따른 시험 전용 캐시 복구 선택"
                if action == "valid_cache_serve"
                else "W48 정책 허용 조건 충족에 따른 R2 자동 복구 선택"
            ),
            "evidence_refs": context["evidence_refs"],
        }

    return diagnosis_judge, recovery_judge


def build_llm_judges(
    *,
    api_key: str,
    model: str,
    urlopen: Any = None,
) -> tuple[Callable[[dict[str, Any]], dict[str, Any]], Callable[[dict[str, Any]], dict[str, Any]]]:
    """[D2] `agents.healing_model`의 `generate_diagnosis`/`generate_recovery`를 연결한다.

    - HTTP 호출당 최대 8초, 재시도 1회, 대기 1초, 단계별 17초 기준은 `healing_model.py` 내부 계약을 그대로 따른다.
    - 워커에서 추가 모델 재시도나 B1 자동 폴백을 수행하지 않는다.
    """
    if not api_key or not model.strip():
        raise RuntimeError("HEALING_JUDGE_MODE=llm requires OPENAI_API_KEY and a non-empty OPENAI_MODEL.")

    def diagnosis_judge(context: dict[str, Any]) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"api_key": api_key, "model": model}
        if urlopen is not None:
            kwargs["urlopen"] = urlopen
        return generate_diagnosis(context, **kwargs)

    def recovery_judge(context: dict[str, Any]) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"api_key": api_key, "model": model}
        if urlopen is not None:
            kwargs["urlopen"] = urlopen
        return generate_recovery(context, **kwargs)

    return diagnosis_judge, recovery_judge


def resolve_worker_judges(
    *,
    app_env: str | None = None,
    judge_mode: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    urlopen: Any = None,
) -> tuple[Callable[[dict[str, Any]], dict[str, Any]], Callable[[dict[str, Any]], dict[str, Any]]]:
    """운영/시험 모드를 분리하고 `APP_ENV=prod`에서 `mock` 판단기 기동을 차단(Fail-closed)한다."""
    resolved_env = (app_env if app_env is not None else os.getenv("APP_ENV", "local")).strip().lower()
    default_mode = "llm" if resolved_env == "prod" else "mock"
    resolved_mode = (judge_mode if judge_mode is not None else os.getenv("HEALING_JUDGE_MODE", "")).strip().lower()
    if not resolved_mode:
        resolved_mode = default_mode

    if resolved_mode not in {"mock", "llm"}:
        raise ValueError(f"지원하지 않는 HEALING_JUDGE_MODE입니다: {resolved_mode}")
    if resolved_env == "prod" and resolved_mode != "llm":
        raise RuntimeError("운영 환경(APP_ENV=prod)에서는 mock 판단기를 활성화할 수 없습니다.")

    if resolved_mode == "mock":
        return _default_offline_judges()

    resolved_key = (api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")).strip()
    resolved_model = (model if model is not None else os.getenv("OPENAI_MODEL", "")).strip()
    if not resolved_model:
        raise RuntimeError("HEALING_JUDGE_MODE=llm requires a non-empty OPENAI_MODEL.")
    return build_llm_judges(api_key=resolved_key, model=resolved_model, urlopen=urlopen)


async def run_worker_forever() -> None:
    redis_url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    worker_id = os.getenv("HEALING_WORKER_ID", f"nol-healing-worker-{os.getpid()}")
    poll_interval_s = float(os.getenv("HEALING_WORKER_POLL_S", "5"))
    identity_raw = os.getenv("HEALING_WORKER_SERVICE_UUID", str(DEFAULT_WORKER_SERVICE_IDENTITY))
    service_identity = UUID(identity_raw)

    decision_mode = os.getenv("HEALING_DECISION_MODE", "agent").strip().lower()
    if decision_mode not in {"agent", "b1"}:
        raise ValueError("HEALING_DECISION_MODE must be agent or b1")
    if decision_mode == "b1":
        # B1 uses checked service evidence and policy; no model is loaded.
        diagnosis_judge = recovery_judge = lambda _: None
    else:
        diagnosis_judge, recovery_judge = resolve_worker_judges()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    async with Redis.from_url(redis_url, decode_responses=True) as redis:
        policy = W48RecoveryPolicy()
        worker = AutoHealingWorker(
            worker_id=worker_id,
            redis=redis,
            diagnosis_judge=diagnosis_judge,
            recovery_judge=recovery_judge,
            decision_mode=decision_mode,
            allow_b1_fallback=decision_mode == "agent",
            service=W48HealingServiceFacade(policy=policy),
            max_concurrency=policy.max_concurrency,
            queue_max=policy.queue_max,
            service_identity=service_identity,
        )
        await worker.reconcile_startup()
        logger.info("Auto-Healing Worker started: worker_id=%s", worker_id)
        while not stop.is_set():
            try:
                await worker.run_once()
            except Exception:
                logger.exception("Auto-Healing Worker tick failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll_interval_s)
            except asyncio.TimeoutError:
                pass


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(run_worker_forever())


if __name__ == "__main__":
    main()
