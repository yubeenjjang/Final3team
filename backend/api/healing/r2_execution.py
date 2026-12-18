"""권오현 DB 복구 상태 머신과 Redis R2 런타임 토글·W48 5분 재검증·원복·사건 종료를 연결하는 실행기.

담당 경계:
- `api.services.healing` / `api.repositories.healing`(권오현 담당)은 단 한 줄도 수정하지 않고 공개 계약만 호출한다.
- 사건 자동 선점(`claim_incident_for_agent`) 및 `backend/agents/*`(한다영 담당)은 중복 구현하지 않는다.
- 이미 생성된 예약(`attempt_id`)을 대상으로:
  1) `claim_reservation(attempt_id)` → `enable_r2_toggle` → `record_application`
  2) 적용 실패 확정 시 `record_application_failure`, 적용 직후 크래시/DB 기록 누락/Redis 유실/고아 토글 복구
  3) W48 5분 지속 재검증(`evaluate_r2_validation`: p95 + 유효 완료율 + 거절률 + 시간 초과율)
  4) `worse` / `no_effect` / `time_limit` 시 **먼저** `disable_r2_toggle` + `record_rollback` 후 `record_validation`
  5) `improved` 시 `record_validation` 및 필요 시 `close_incident` / 후속 만료 원복 기록까지 원자적 순서로 연결한다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

from api.errors import ApiError
from api.healing.policy import (
    DEFAULT_MAX_MINUTES,
    DEFAULT_R2_MAX_CONCURRENCY,
    DEFAULT_R2_QUEUE_MAX,
    POLICY_VERSION,
    W48RecoveryPolicy,
)
from api.healing.r2_runtime import (
    ACTIVE_ACTION_KEY,
    DEFAULT_QUEUE_TIMEOUT_S,
    R2_KEY_PREFIX,
    R2ToggleConflictError,
    R2ToggleState,
    disable_r2_toggle,
    enable_r2_toggle,
    get_r2_toggle_record,
    reconcile_r2_with_db_state,
)
from api.healing.validation import (
    RECOVERY_SUSTAIN_SECONDS,
    ValidationOutcome,
    evaluate_r2_validation,
)
from api.schemas.healing import MetricsQuery, RouteMetricInput
from api.services import healing as healing_module


def _utc(dt: datetime | None = None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        raise ValueError("시간대(timezone)가 포함된 datetime이 필요합니다.")
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class R2ExecutionReceipt:
    status: Literal[
        "applied",
        "already_applied",
        "recovered_claimed_application",
        "not_claimable",
        "application_failed",
        "apply_uncertain",
    ]
    attempt_id: str
    incident_id: str | None = None
    enabled_at: datetime | None = None
    expires_at: datetime | None = None
    toggle_state: R2ToggleState | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class R2ValidationStepReceipt:
    status: Literal[
        "pending",
        "improved",
        "rolled_back_worse",
        "rolled_back_no_effect",
        "already_validated",
    ]
    attempt_id: str
    incident_id: str
    validation_result: Literal["pending", "improved", "no_effect", "worse"]
    stop_reason: str | None
    rolled_back: bool
    incident_closed: bool
    final_mode: Literal["normal_recovered", "unresolved"] | None
    outcome: ValidationOutcome | None = None


class R2RecoveryCoordinator:
    """R2 예약 선점·토글 적용·불일치 복구·5분 지속 재검증·안전 원복·사건 종료 코디네이터."""

    def __init__(
        self,
        redis: Redis,
        *,
        healing_service: healing_module.HealingService | None = None,
        service_module: Any = healing_module,
        max_concurrency: int = DEFAULT_R2_MAX_CONCURRENCY,
        queue_max: int = DEFAULT_R2_QUEUE_MAX,
        queue_timeout_s: float = DEFAULT_QUEUE_TIMEOUT_S,
        sustain_seconds: int = RECOVERY_SUSTAIN_SECONDS,
        active_key: str = ACTIVE_ACTION_KEY,
        key_prefix: str = R2_KEY_PREFIX,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.redis = redis
        self.service_module = service_module
        self.healing_service = healing_service or healing_module.HealingService(
            W48RecoveryPolicy(max_concurrency=max_concurrency, queue_max=queue_max)
        )
        self.max_concurrency = max_concurrency
        self.queue_max = queue_max
        self.queue_timeout_s = queue_timeout_s
        self.sustain_seconds = sustain_seconds
        self.active_key = active_key
        self.key_prefix = key_prefix
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _now(self, override: datetime | None = None) -> datetime:
        return _utc(override if override is not None else self._clock())

    @staticmethod
    def _max_minutes(reservation: Mapping[str, Any]) -> int:
        stop = reservation.get("stop_condition")
        if isinstance(stop, Mapping) and type(stop.get("max_minutes")) is int and stop["max_minutes"] > 0:
            return int(stop["max_minutes"])
        return DEFAULT_MAX_MINUTES

    async def execute_reservation(
        self,
        attempt_id: str,
        *,
        now: datetime | None = None,
    ) -> R2ExecutionReceipt:
        """예약된 R2 시도를 선점·적용·DB 기록하거나, 중단된 `claimed`/`applied` 시도를 안전하게 복구한다."""
        reservation = await asyncio.to_thread(self.service_module.get_reservation, attempt_id)
        incident_id = str(reservation["incident_id"])
        action = str(reservation["action"])
        if action != "bounded_queue_adjust":
            raise ValueError(f"R2 실행기는 bounded_queue_adjust만 처리합니다: {action}")

        status = reservation["status"]

        # 1) 이미 applied 상태면 중복 적용 없이 Redis 유실 여부만 정합성 복구 후 반환
        if status == "applied":
            detail = await asyncio.to_thread(self.service_module.incident_detail, incident_id)
            attempt_row = next(
                (item for item in detail.recovery_attempts if item["attempt_id"] == attempt_id),
                None,
            )
            current = self._now(now)
            reconciled = await reconcile_r2_with_db_state(
                self.redis,
                db_active_attempt=(
                    {**attempt_row, "stop_condition": reservation.get("stop_condition")}
                    if attempt_row is not None
                    else None
                ),
                max_concurrency=self.max_concurrency,
                queue_max=self.queue_max,
                queue_timeout_s=self.queue_timeout_s,
                now=current,
                active_key=self.active_key,
                key_prefix=self.key_prefix,
            )
            state = reconciled.state
            return R2ExecutionReceipt(
                status="already_applied",
                attempt_id=attempt_id,
                incident_id=incident_id,
                enabled_at=_utc(reservation["action_enabled_at"]) if reservation.get("action_enabled_at") else None,
                expires_at=state.expires_at if state is not None else None,
                toggle_state=state,
                detail=reconciled.outcome,
            )

        # 2) 이미 claimed 상태(토글 적용 직후 Worker 크래시 또는 record_application 직전 실패 후 재시도)
        if status == "claimed":
            return await self._resume_claimed_reservation(reservation, now=now)

        # 3) failed / cancelled 등 더 이상 선점 불가
        if status != "reserved":
            return R2ExecutionReceipt(
                status="not_claimable",
                attempt_id=attempt_id,
                incident_id=incident_id,
                detail=f"reservation_status={status}",
            )

        # 4) reserved -> 원자적 선점(claim_reservation: 최신 정책·예산·근거 재검증)
        claimed = await asyncio.to_thread(self.healing_service.claim_reservation, attempt_id)
        if claimed is None:
            latest = await asyncio.to_thread(self.service_module.get_reservation, attempt_id)
            if latest["status"] == "applied":
                return await self.execute_reservation(attempt_id, now=now)
            return R2ExecutionReceipt(
                status="not_claimable",
                attempt_id=attempt_id,
                incident_id=incident_id,
                detail=f"claim_rejected:{latest['status']}",
            )

        return await self._apply_claimed_reservation(claimed, is_recovery=False, now=now)

    async def _resume_claimed_reservation(
        self,
        reservation: Mapping[str, Any],
        *,
        now: datetime | None = None,
    ) -> R2ExecutionReceipt:
        """`claimed` 상태에서 중단된 시도를 점검해 채택 기록하거나 안전하게 재적용한다."""
        attempt_id = str(reservation["attempt_id"])
        incident_id = str(reservation["incident_id"])
        claimed_at = _utc(reservation["claimed_at"])
        current = max(self._now(now), claimed_at)

        try:
            record = await get_r2_toggle_record(self.redis, now=current, active_key=self.active_key)
        except RedisError:
            # API 설계서 §5-7: 적용 여부가 불확실하면 failed로 확정하지 않고 claimed 상태로 유지
            return R2ExecutionReceipt(
                status="apply_uncertain",
                attempt_id=attempt_id,
                incident_id=incident_id,
                detail="redis_unavailable_during_claim_recovery",
            )

        if record is not None and record.state.attempt_id == attempt_id:
            enabled_at = max(record.state.enabled_at, claimed_at)
            await asyncio.to_thread(
                self.service_module.record_application,
                attempt_id,
                enabled_at=enabled_at,
            )
            if record.expired:
                await disable_r2_toggle(
                    self.redis,
                    attempt_id=attempt_id,
                    active_key=self.active_key,
                    key_prefix=self.key_prefix,
                )
            return R2ExecutionReceipt(
                status="recovered_claimed_application",
                attempt_id=attempt_id,
                incident_id=incident_id,
                enabled_at=enabled_at,
                expires_at=record.state.expires_at,
                toggle_state=None if record.expired else record.state,
                detail="adopted_existing_redis_toggle",
            )

        if current >= claimed_at + timedelta(minutes=self._max_minutes(reservation)):
            # The original Redis receipt may have passed its safety TTL. Its
            # application time is unknowable, so a fresh toggle would reset
            # the W48 budget and falsely count a new recovery attempt.
            return R2ExecutionReceipt(
                status="apply_uncertain", attempt_id=attempt_id, incident_id=incident_id,
                detail="claimed_receipt_expired_without_application_record",
            )
        return await self._apply_claimed_reservation(reservation, is_recovery=True, now=current)

    async def _apply_claimed_reservation(
        self,
        claimed: Mapping[str, Any],
        *,
        is_recovery: bool,
        now: datetime | None = None,
    ) -> R2ExecutionReceipt:
        attempt_id = str(claimed["attempt_id"])
        incident_id = str(claimed["incident_id"])
        claimed_at = _utc(claimed["claimed_at"])
        apply_at = max(self._now(now), claimed_at)
        max_minutes = self._max_minutes(claimed)

        try:
            receipt = await enable_r2_toggle(
                self.redis,
                attempt_id=attempt_id,
                incident_id=incident_id,
                max_concurrency=self.max_concurrency,
                queue_max=self.queue_max,
                queue_timeout_s=self.queue_timeout_s,
                max_minutes=max_minutes,
                policy_version=str(claimed.get("policy_version") or POLICY_VERSION),
                now=apply_at,
                active_key=self.active_key,
            )
        except R2ToggleConflictError as conflict:
            # 다른 attempt_id가 점유하고 있어 이 시도는 켜진 적 없음이 확실하므로 application_failed 기록
            failed_at = max(self._now(now), claimed_at)
            await asyncio.to_thread(
                self.service_module.record_application_failure,
                attempt_id,
                failed_at=failed_at,
            )
            return R2ExecutionReceipt(
                status="application_failed",
                attempt_id=attempt_id,
                incident_id=incident_id,
                detail=f"toggle_conflict:{conflict.active_attempt_id}",
            )
        except RedisError:
            # Redis 응답 유실 등 적용 여부를 판별할 수 없는 경우 claimed 상태를 보존해 재확인 가능하게 둔다.
            # 단, 연결 거절 전이 확인되도록 재조회가 성공하고 키가 없으면 failed 처리한다.
            try:
                verify = await get_r2_toggle_record(self.redis, now=apply_at, active_key=self.active_key)
            except RedisError:
                return R2ExecutionReceipt(
                    status="apply_uncertain",
                    attempt_id=attempt_id,
                    incident_id=incident_id,
                    detail="redis_error_uncertain_application",
                )
            if verify is None or verify.state.attempt_id != attempt_id:
                await asyncio.to_thread(
                    self.service_module.record_application_failure,
                    attempt_id,
                    failed_at=apply_at,
                )
                return R2ExecutionReceipt(
                    status="application_failed",
                    attempt_id=attempt_id,
                    incident_id=incident_id,
                    detail="verified_never_enabled",
                )
            receipt_state = verify.state
        else:
            receipt_state = receipt.state

        enabled_at = max(receipt_state.enabled_at, claimed_at)
        await asyncio.to_thread(
            self.service_module.record_application,
            attempt_id,
            enabled_at=enabled_at,
        )
        return R2ExecutionReceipt(
            status="recovered_claimed_application" if is_recovery else "applied",
            attempt_id=attempt_id,
            incident_id=incident_id,
            enabled_at=enabled_at,
            expires_at=receipt_state.expires_at,
            toggle_state=receipt_state,
        )

    async def reconcile_incident(
        self,
        incident_id: str,
        *,
        now: datetime | None = None,
    ) -> list[str]:
        """사건 단위로 Redis↔DB 불일치(적용 후 크래시·Redis 유실·종료 후 고아 토글)를 일괄 복구한다."""
        current = self._now(now)
        detail = await asyncio.to_thread(self.service_module.incident_detail, incident_id)
        actions_taken: list[str] = []

        # 1) 사건이 이미 closed 상태면 해당 사건의 Redis 토글이 남아 있을 경우 즉시 정리
        if detail.status == "closed":
            record = await get_r2_toggle_record(self.redis, now=current, active_key=self.active_key)
            if record is not None and record.state.incident_id == incident_id:
                await disable_r2_toggle(
                    self.redis,
                    attempt_id=record.state.attempt_id,
                    active_key=self.active_key,
                    key_prefix=self.key_prefix,
                )
                actions_taken.append(f"disabled_closed_incident_toggle:{record.state.attempt_id}")
            return actions_taken

        # 2) claimed 상태로 멈춘 예약이 있으면 재개·채택 복구
        for plan in detail.recovery_plans:
            if plan.get("reservation_status") == "claimed" and plan.get("action") == "bounded_queue_adjust":
                res = await self.execute_reservation(str(plan["attempt_id"]), now=current)
                actions_taken.append(f"{res.status}:{res.attempt_id}")
                detail = await asyncio.to_thread(self.service_module.incident_detail, incident_id)

        # 3) applied 상태이나 아직 action_disabled_at이 없는 활성 시도와 Redis 정합성 맞춤
        active_attempt = next(
            (
                att
                for att in reversed(detail.recovery_attempts)
                if att.get("action") == "bounded_queue_adjust"
                and att.get("action_enabled_at") is not None
                and att.get("action_disabled_at") is None
            ),
            None,
        )
        matching_plan = (
            next((p for p in detail.recovery_plans if p.get("attempt_id") == active_attempt["attempt_id"]), None)
            if active_attempt is not None
            else None
        )
        reconciled = await reconcile_r2_with_db_state(
            self.redis,
            db_active_attempt=(
                {**active_attempt, "stop_condition": matching_plan.get("stop_condition") if matching_plan else None}
                if active_attempt is not None
                else None
            ),
            max_concurrency=self.max_concurrency,
            queue_max=self.queue_max,
            queue_timeout_s=self.queue_timeout_s,
            now=current,
            active_key=self.active_key,
            key_prefix=self.key_prefix,
        )
        actions_taken.append(f"reconcile:{reconciled.outcome}")
        return actions_taken

    async def validate_and_finalize(
        self,
        attempt_id: str,
        *,
        evaluated_at: datetime | None = None,
        after_action_metrics: Sequence[RouteMetricInput] = (),
        max_validation_seconds: int | None = None,
        auto_close: bool = True,
        disable_on_improved_close: bool = True,
    ) -> R2ValidationStepReceipt:
        """적용된 R2 시도에 대해 W48 5분 지속 재검증을 수행하고 원복·재검증 기록·사건 종료를 연결한다.

        - 모의 시험(`injected_test=True`)은 `after_action_metrics`로 전달된 10초 창(또는 이미 DB에 저장된 `after_action` 창)을 평가하고,
          판정 확정 시 신규 `after_action_metrics`를 `record_validation(..., metrics=...)`에 전달해 DB에 함께 기록한다.
        - 실서비스(`injected_test=False`)는 `route_metrics`에 이미 수집된 `live` 10초 창(`window_at >= enabled_at`)을 조회해 평가한다.
        - `worse` / `no_effect`(`time_limit` 포함) 판정 시 **반드시 먼저** Redis R2 토글을 해제(`disable_r2_toggle`)하고
          `record_rollback`을 호출한 뒤 `record_validation`을 호출한다(008 트리거 및 `ROLLBACK_NOT_RECORDED` 계약 준수).
        """
        reservation = await asyncio.to_thread(self.service_module.get_reservation, attempt_id)
        incident_id = str(reservation["incident_id"])
        if reservation["status"] == "claimed":
            resumed = await self.execute_reservation(attempt_id, now=evaluated_at)
            if resumed.status not in ("applied", "already_applied", "recovered_claimed_application"):
                raise ApiError(409, "ATTEMPT_NOT_APPLIED", "조치 적용이 확인되지 않아 재검증할 수 없어요.")
            reservation = await asyncio.to_thread(self.service_module.get_reservation, attempt_id)

        detail = await asyncio.to_thread(self.service_module.incident_detail, incident_id)
        attempt_row = next((item for item in detail.recovery_attempts if item["attempt_id"] == attempt_id), None)
        if attempt_row is None:
            raise ApiError(409, "ATTEMPT_NOT_APPLIED", "조치 적용 기록이 필요해요.")

        existing_result = attempt_row["validation_result"]
        if existing_result != "pending":
            return R2ValidationStepReceipt(
                status="already_validated",
                attempt_id=attempt_id,
                incident_id=incident_id,
                validation_result=existing_result,
                stop_reason=attempt_row.get("stop_reason"),
                rolled_back=attempt_row.get("action_disabled_at") is not None,
                incident_closed=detail.status == "closed",
                final_mode=detail.final_mode,
            )

        enabled_at = _utc(attempt_row["action_enabled_at"])
        current = max(self._now(evaluated_at), enabled_at)
        max_minutes = self._max_minutes(reservation)
        action_expires_at = enabled_at + timedelta(minutes=max_minutes)
        eval_budget_s = (
            max_validation_seconds
            if max_validation_seconds is not None
            else max(self.sustain_seconds, max_minutes * 60)
        )
        action_expired = current >= action_expires_at

        # 평가용 시계열 수집: DB 저장된 창 + 호출자가 넘긴 미저장 after_action_metrics 병합
        phase = "after_action" if detail.test_mode else "live"
        stored_series = await asyncio.to_thread(
            self.service_module.route_metrics,
            MetricsQuery(
                incident_id=incident_id if detail.test_mode else None,
                simulation_id=detail.simulation_id if detail.test_mode else None,
                phase=phase,
                window="10s",
                from_at=enabled_at,
                to_at=current,
            ),
        )
        evaluation_rows: list[Any] = list(stored_series.series) + list(after_action_metrics)
        r2_shed_by_window = await self._load_r2_shed_counts(evaluation_rows)

        diagnosis_input = await asyncio.to_thread(self.service_module.build_diagnosis_input, incident_id)
        before_snapshot = {
            "detection": detail.detection,
            "metrics_baseline": detail.metrics_baseline,
            "metrics_before": detail.metrics_before,
        }

        outcome = evaluate_r2_validation(
            evaluation_rows,
            enabled_at=enabled_at,
            evaluated_at=current,
            detection_rule=detail.detection_rule,
            incident_before_metrics=before_snapshot,
            diagnosis_input=diagnosis_input,
            sustain_seconds=self.sustain_seconds,
            max_evaluation_seconds=eval_budget_s,
            action_expired=action_expired,
            r2_shed_by_window=r2_shed_by_window,
        )

        if outcome.decision == "pending":
            return R2ValidationStepReceipt(
                status="pending",
                attempt_id=attempt_id,
                incident_id=incident_id,
                validation_result="pending",
                stop_reason=None,
                rolled_back=False,
                incident_closed=False,
                final_mode=None,
                outcome=outcome,
            )

        assert outcome.stop_reason is not None

        # 실패(worse / no_effect / time_limit) 판정: 반드시 Redis 토글 해제 -> record_rollback -> record_validation 순서!
        if outcome.rollback_required:
            await disable_r2_toggle(
                self.redis,
                attempt_id=attempt_id,
                active_key=self.active_key,
                key_prefix=self.key_prefix,
            )
            rollback_reason = outcome.rollback_reason or "재검증 기준 미달 원복"
            await asyncio.to_thread(
                self.service_module.record_rollback,
                attempt_id,
                disabled_at=current,
                reason=rollback_reason,
            )
            await asyncio.to_thread(
                self.service_module.record_validation,
                attempt_id,
                validated_at=current,
                result=outcome.decision,
                stop_reason=outcome.stop_reason,
                after_metrics=outcome.after_metrics,
                metrics=tuple(after_action_metrics),
            )
            closed = False
            final_mode: Literal["normal_recovered", "unresolved"] | None = None
            if auto_close:
                offered, verified = self._outcome_counts(detail, diagnosis_input, outcome)
                await asyncio.to_thread(
                    self.service_module.close_incident,
                    incident_id,
                    attempt_id=attempt_id,
                    closed_at=current,
                    final_mode="unresolved",
                    offered_requests=offered,
                    verified_route_count=verified,
                    ui_data_mode="degraded",
                )
                closed = True
                final_mode = "unresolved"

            step_status: Literal["rolled_back_worse", "rolled_back_no_effect"] = (
                "rolled_back_worse" if outcome.decision == "worse" else "rolled_back_no_effect"
            )
            return R2ValidationStepReceipt(
                status=step_status,
                attempt_id=attempt_id,
                incident_id=incident_id,
                validation_result=outcome.decision,
                stop_reason=outcome.stop_reason,
                rolled_back=True,
                incident_closed=closed,
                final_mode=final_mode,
                outcome=outcome,
            )

        # 정상 복귀(improved) 판정: record_validation -> (선택적 정상 종료 시 토글 해제 및 008 허용 1회 해제 기록) -> close_incident
        await asyncio.to_thread(
            self.service_module.record_validation,
            attempt_id,
            validated_at=current,
            result="improved",
            stop_reason="improved",
            after_metrics=outcome.after_metrics,
            metrics=tuple(after_action_metrics),
        )
        rolled_back = False
        if disable_on_improved_close:
            await disable_r2_toggle(
                self.redis,
                attempt_id=attempt_id,
                active_key=self.active_key,
                key_prefix=self.key_prefix,
            )
            await asyncio.to_thread(
                self.service_module.record_rollback,
                attempt_id,
                disabled_at=current,
                reason="5분 연속 정상 복귀 확인 완료 후 보호 토글 해제",
            )
            rolled_back = True

        closed = False
        final_mode = None
        if auto_close:
            offered, verified = self._outcome_counts(detail, diagnosis_input, outcome)
            await asyncio.to_thread(
                self.service_module.close_incident,
                incident_id,
                attempt_id=attempt_id,
                closed_at=current,
                final_mode="normal_recovered",
                offered_requests=offered,
                verified_route_count=verified,
                ui_data_mode="normal",
            )
            closed = True
            final_mode = "normal_recovered"

        return R2ValidationStepReceipt(
            status="improved",
            attempt_id=attempt_id,
            incident_id=incident_id,
            validation_result="improved",
            stop_reason="improved",
            rolled_back=rolled_back,
            incident_closed=closed,
            final_mode=final_mode,
            outcome=outcome,
        )

    async def _load_r2_shed_counts(self, rows: Sequence[Any]) -> dict[int, int] | None:
        """DB에서 조회한 10초 창에 대해 Redis `w49:a04:v1:saved:<start>`의 `r2_shed_count`를 보강한다."""
        from api.healing.metrics import Collector

        starts: list[int] = []
        for row in rows:
            w_at = row.get("window_at") if isinstance(row, Mapping) else getattr(row, "window_at", None)
            if isinstance(w_at, datetime):
                starts.append(int(_utc(w_at).timestamp()))
        if not starts:
            return None
        unique_starts = sorted(set(starts))
        keys = [Collector.saved(start) for start in unique_starts]
        try:
            raw_values = await self.redis.mget(keys)
        except RedisError:
            return None
        mapping: dict[int, int] = {}
        for start, raw in zip(unique_starts, raw_values):
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(parsed, Mapping) and type(parsed.get("r2_shed_count")) is int:
                mapping[start] = max(0, int(parsed["r2_shed_count"]))
        return mapping or None

    @staticmethod
    def _outcome_counts(
        detail: Any,
        diagnosis_input: Mapping[str, Any] | None,
        outcome: ValidationOutcome,
    ) -> tuple[int, int]:
        if outcome.offered_requests > 0:
            return outcome.offered_requests, min(outcome.valid_completed_count, outcome.offered_requests)
        impact = diagnosis_input.get("impact_30s") if isinstance(diagnosis_input, Mapping) else None
        if isinstance(impact, Mapping) and int(impact.get("offered_requests") or 0) > 0:
            offered = int(impact["offered_requests"])
            completed = int(impact.get("valid_completed_count") or 0)
            return offered, min(completed, offered)
        offered_load = getattr(detail, "offered_load", None)
        if isinstance(offered_load, Mapping) and int(offered_load.get("offered_requests") or 0) > 0:
            offered = int(offered_load["offered_requests"])
            return offered, 0
        return 0, 0
