"""W48 정책 기반 복구 조치 뒤 5분 지속 재검증 판정기(p95·유효 완료율·거절률·시간 초과율).

기준 문서:
- `Docs/Step 4/evidence/auto-healing/healing-history/W48_복구정책_v1.md` §1·§4:
  - 각 30초 관측창(연속 10초 창 3개)에 유효 완료 표본 30개 이상(`MIN_SAMPLES = 30`).
    미달 창은 `insufficient_sample`로 취급하며 p95만으로 정상 복귀를 판정하지 않는다.
  - 정상 복귀(`improved`): 유효한 연속 관측창에서 `p95 <= 3,000ms`가 **5분(300초 = 10초 창 30개) 연속 유지**되고,
    **거절률·시간 초과율·유효 완료율**이 장애 전(또는 장애 구간) 기준보다 악화되지 않았을 때만 확정한다.
    순간 회복이나 접수(202) 성공은 복귀가 아니다.
  - 악화(`worse`): 조치 뒤 유효 완료율이 장애 구간보다 떨어지거나 거절률·시간 초과율이 증가하면 즉시 원복 대상(`worse`).
  - 효과 없음(`no_effect`) / 시간 만료(`time_limit`): 정해진 시간(`stop_condition.max_minutes` 또는 재검증 제한 시간) 안에
    5분 연속 정상 복귀를 달성하지 못하면 원복 후 `no_effect`로 판정한다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Literal

from api.healing.policy import DEFAULT_DETECTION_P95_MS, parse_detection_threshold_ms

METRIC_SLOT_S = 10
COHORT_SLOTS = 3  # 30초 슬라이딩 관측창 = 연속 10초 창 3개
COHORT_SECONDS = METRIC_SLOT_S * COHORT_SLOTS
MIN_COHORT_VALID_SAMPLES = 30
RECOVERY_SUSTAIN_SECONDS = 300  # 5분 연속 유지 = 연속 10초 창 30개
RECOVERY_SUSTAIN_SLOTS = RECOVERY_SUSTAIN_SECONDS // METRIC_SLOT_S
MIN_ABORT_EVAL_SLOTS = COHORT_SLOTS  # 최소 30초(연속 3개 창) 관측 후 조기 악화 판정
# STEP 5-6-1: 비안전성 성능 악화는 표본 중복 없는 연속 2개 30초 코호트(60초 = 6개 창) 확인 후 원복
DEFAULT_WORSE_CONSECUTIVE_COHORTS = 2
# STEP 5-11: R2 적용 직후 초기 대기열 정리·안정화 구간(잠정 20초 = 10초 창 2개)
PROVISIONAL_STABILIZATION_SECONDS = 20
# 잠정 기준(실측 재검증 대상): B1 실측 유효 완료율(~80%) 기반 보호 효과 최소 하한 및 최대 허용 하락폭
PROVISIONAL_MIN_EFFECTIVE_VALID_RATE = 0.70
PROVISIONAL_MAX_R2_SHED_VALID_DROP = 0.30
MIN_EFFECTIVE_VALID_RATE = PROVISIONAL_MIN_EFFECTIVE_VALID_RATE
RATE_EPSILON = 1e-6

ValidationDecision = Literal["pending", "improved", "no_effect", "worse"]
StopReason = Literal["improved", "no_effect", "worse", "time_limit"]
AssessmentState = Literal[
    "protection_effective",
    "service_degraded",
    "insufficient_evidence",
    "normal_recovered",
]


@dataclass(frozen=True, slots=True)
class ReferenceRates:
    """조치 후 비교 기준(장애 전 baseline 우선, 없으면 장애 구간 before/impact 기준)."""

    source: Literal["baseline", "before", "none"]
    p95_ms: float | None
    valid_completed_rate: float | None
    rejection_rate: float | None
    timeout_rate: float | None
    error_rate: float | None
    actual_error_rate: float | None = None
    offered_requests: int | None = None


@dataclass(frozen=True, slots=True)
class ValidationOutcome:
    decision: ValidationDecision
    stop_reason: StopReason | None
    rollback_required: bool
    rollback_reason: str | None
    sustained_healthy_s: int
    evaluated_windows: int
    offered_requests: int
    valid_completed_count: int
    after_metrics: dict[str, Any]
    assessment_state: AssessmentState = "insufficient_evidence"


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("시간대(timezone)가 포함된 datetime이 필요합니다.")
    return dt.astimezone(timezone.utc)


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _int_or_zero(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    return int(value)


def _row_field(row: Any, name: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)


def extract_reference_rates(
    *,
    incident_before_metrics: Mapping[str, Any] | None = None,
    diagnosis_input: Mapping[str, Any] | None = None,
) -> ReferenceRates:
    """사건 스냅샷(`metrics_baseline` / `metrics_before`)과 `build_diagnosis_input`에서 비교 기준율을 추출한다.

    - 정상 복귀(`improved`)는 장애 전 기준(`baseline`)이 있으면 baseline 대비 악화 없음을 확인하고,
      baseline이 없을 때는 장애 구간(`before` / `impact_30s`) 대비 악화 없음을 확인한다.
    """
    baseline_30s = diagnosis_input.get("baseline_30s") if isinstance(diagnosis_input, Mapping) else None
    if isinstance(baseline_30s, Mapping) and baseline_30s.get("complete") is True:
        offered = _int_or_zero(baseline_30s.get("offered_requests"))
        if offered > 0:
            completed = _int_or_zero(baseline_30s.get("valid_completed_count"))
            rejections = _int_or_zero(baseline_30s.get("rejections"))
            timeouts = _int_or_zero(baseline_30s.get("timeouts"))
            errors = _int_or_zero(baseline_30s.get("errors"))
            return ReferenceRates(
                source="baseline",
                p95_ms=_float_or_none(baseline_30s.get("p95_ms")),
                valid_completed_rate=completed / offered,
                rejection_rate=rejections / offered,
                timeout_rate=timeouts / offered,
                error_rate=(rejections + timeouts + errors) / offered,
                actual_error_rate=errors / offered,
                offered_requests=offered,
            )

    snap_baseline = (
        incident_before_metrics.get("metrics_baseline")
        if isinstance(incident_before_metrics, Mapping)
        else None
    )
    if isinstance(snap_baseline, Mapping) and snap_baseline:
        offered = _int_or_zero(snap_baseline.get("offered_requests"))
        valid_rate = _float_or_none(
            snap_baseline.get("valid_route_rate")
            if "valid_route_rate" in snap_baseline
            else snap_baseline.get("valid_completed_rate")
        )
        rej_count = snap_baseline.get("rejections")
        to_count = snap_baseline.get("timeouts")
        rej_rate = _float_or_none(snap_baseline.get("rejection_rate"))
        if rej_rate is None and rej_count is not None and offered > 0:
            rej_rate = _int_or_zero(rej_count) / offered
        elif rej_rate is None and rej_count == 0:
            rej_rate = 0.0
        to_rate = _float_or_none(snap_baseline.get("timeout_rate"))
        if to_rate is None and to_count is not None and offered > 0:
            to_rate = _int_or_zero(to_count) / offered
        elif to_rate is None and to_count == 0:
            to_rate = 0.0
        err_rate = _float_or_none(snap_baseline.get("error_rate"))
        if valid_rate is not None or rej_rate is not None or to_rate is not None or err_rate is not None:
            return ReferenceRates(
                source="baseline",
                p95_ms=_float_or_none(snap_baseline.get("p95_ms")),
                valid_completed_rate=valid_rate,
                rejection_rate=rej_rate,
                timeout_rate=to_rate,
                error_rate=err_rate,
            )

    return extract_fault_rates(
        incident_before_metrics=incident_before_metrics,
        diagnosis_input=diagnosis_input,
    )


def extract_fault_rates(
    *,
    incident_before_metrics: Mapping[str, Any] | None = None,
    diagnosis_input: Mapping[str, Any] | None = None,
) -> ReferenceRates:
    """조치 직전 장애 구간(`impact_30s` / `metrics_before`) 기준율을 추출한다(조기 악화 `worse` 판정 기준)."""
    impact_30s = diagnosis_input.get("impact_30s") if isinstance(diagnosis_input, Mapping) else None
    if isinstance(impact_30s, Mapping) and _int_or_zero(impact_30s.get("offered_requests")) > 0:
        offered = _int_or_zero(impact_30s.get("offered_requests"))
        completed = _int_or_zero(impact_30s.get("valid_completed_count"))
        rejections = _int_or_zero(impact_30s.get("rejections"))
        timeouts = _int_or_zero(impact_30s.get("timeouts"))
        errors = _int_or_zero(impact_30s.get("errors"))
        det = diagnosis_input.get("detection") if isinstance(diagnosis_input, Mapping) else None
        p95 = _float_or_none(det.get("p95_ms")) if isinstance(det, Mapping) else None
        return ReferenceRates(
            source="before",
            p95_ms=p95,
            valid_completed_rate=completed / offered,
            rejection_rate=rejections / offered,
            timeout_rate=timeouts / offered,
            error_rate=(rejections + timeouts + errors) / offered,
            actual_error_rate=errors / offered,
            offered_requests=offered,
        )

    snap_before = (
        incident_before_metrics.get("metrics_before")
        if isinstance(incident_before_metrics, Mapping)
        else None
    )
    det = (
        incident_before_metrics.get("detection")
        if isinstance(incident_before_metrics, Mapping)
        else None
    )
    if isinstance(snap_before, Mapping) and snap_before:
        offered = _int_or_zero(snap_before.get("offered_requests"))
        valid_rate = _float_or_none(
            snap_before.get("valid_route_rate")
            if "valid_route_rate" in snap_before
            else snap_before.get("valid_completed_rate")
        )
        rej_rate = _float_or_none(snap_before.get("rejection_rate"))
        if rej_rate is None and snap_before.get("rejections") is not None and offered > 0:
            rej_rate = _int_or_zero(snap_before.get("rejections")) / offered
        to_rate = _float_or_none(snap_before.get("timeout_rate"))
        if to_rate is None and snap_before.get("timeouts") is not None and offered > 0:
            to_rate = _int_or_zero(snap_before.get("timeouts")) / offered
        err_rate = _float_or_none(snap_before.get("error_rate"))
        p95 = _float_or_none(snap_before.get("p95_ms")) or (
            _float_or_none(det.get("p95_ms")) if isinstance(det, Mapping) else None
        )
        return ReferenceRates(
            source="before",
            p95_ms=p95,
            valid_completed_rate=valid_rate,
            rejection_rate=rej_rate,
            timeout_rate=to_rate,
            error_rate=err_rate,
        )

    p95_only = _float_or_none(det.get("p95_ms")) if isinstance(det, Mapping) else None
    return ReferenceRates(
        source="before" if p95_only is not None else "none",
        p95_ms=p95_only,
        valid_completed_rate=None,
        rejection_rate=None,
        timeout_rate=None,
        error_rate=None,
    )


def _cohort_healthy(
    cohort: Sequence[Any],
    *,
    threshold_ms: float,
    recovery_ref: ReferenceRates,
    min_cohort_samples: int,
    max_rejection_rate_allowance: float,
    max_timeout_rate_allowance: float,
    min_valid_rate_floor: float,
) -> tuple[bool, str]:
    """연속 3개 10초 창(30초 슬라이딩 관측창)이 W48 정상 복귀 조건을 만족하는지 검사한다."""
    slot_delta = timedelta(seconds=METRIC_SLOT_S)
    starts = [_utc(_row_field(row, "window_at")) for row in cohort]
    for idx in range(1, len(starts)):
        if starts[idx] - starts[idx - 1] != slot_delta:
            return False, "window_gap"

    offered = sum(_int_or_zero(_row_field(row, "offered_requests")) for row in cohort)
    valid_completed = sum(_int_or_zero(_row_field(row, "valid_completed_count")) for row in cohort)
    rejections = sum(_int_or_zero(_row_field(row, "rejections")) for row in cohort)
    timeouts = sum(_int_or_zero(_row_field(row, "timeouts")) for row in cohort)
    errors = sum(_int_or_zero(_row_field(row, "errors")) for row in cohort)

    if valid_completed < min_cohort_samples or offered <= 0:
        return False, "insufficient_sample"

    p95_values = [_float_or_none(_row_field(row, "p95_ms")) for row in cohort]
    if any(val is None or val > threshold_ms for val in p95_values):
        return False, "p95_above_threshold"

    valid_rate = valid_completed / offered
    rejection_rate = rejections / offered
    timeout_rate = timeouts / offered
    error_rate = (rejections + timeouts + errors) / offered

    target_valid_rate = (
        recovery_ref.valid_completed_rate
        if recovery_ref.valid_completed_rate is not None
        else min_valid_rate_floor
    )
    if valid_rate + RATE_EPSILON < target_valid_rate:
        return False, "valid_route_rate_degraded"

    max_rej = (
        recovery_ref.rejection_rate
        if recovery_ref.rejection_rate is not None
        else max_rejection_rate_allowance
    )
    if rejection_rate - RATE_EPSILON > max_rej:
        return False, "rejection_rate_increased"

    max_to = (
        recovery_ref.timeout_rate
        if recovery_ref.timeout_rate is not None
        else max_timeout_rate_allowance
    )
    if timeout_rate - RATE_EPSILON > max_to:
        return False, "timeout_rate_increased"

    if recovery_ref.error_rate is not None and error_rate - RATE_EPSILON > recovery_ref.error_rate:
        return False, "error_rate_increased"

    return True, "healthy"


def _summarize_windows(
    rows: Sequence[Any],
    *,
    r2_shed_by_window: Mapping[int, int] | None = None,
) -> dict[str, Any]:
    offered = sum(_int_or_zero(_row_field(row, "offered_requests")) for row in rows)
    accepted = sum(_int_or_zero(_row_field(row, "accepted_count")) for row in rows)
    completed = sum(_int_or_zero(_row_field(row, "valid_completed_count")) for row in rows)
    rejections = sum(_int_or_zero(_row_field(row, "rejections")) for row in rows)
    timeouts = sum(_int_or_zero(_row_field(row, "timeouts")) for row in rows)
    errors = sum(_int_or_zero(_row_field(row, "errors")) for row in rows)

    r2_shed_total = 0
    non_r2_rejections_total = 0
    r2_shed_known = False
    for row in rows:
        row_rej = _int_or_zero(_row_field(row, "rejections"))
        explicit_shed = _row_field(row, "r2_shed_count")
        if explicit_shed is None and r2_shed_by_window is not None:
            w_at = _row_field(row, "window_at")
            if isinstance(w_at, datetime):
                explicit_shed = r2_shed_by_window.get(int(_utc(w_at).timestamp()))
        if explicit_shed is not None and not isinstance(explicit_shed, bool):
            r2_shed_known = True
            shed_val = max(0, min(int(explicit_shed), row_rej))
            r2_shed_total += shed_val
            non_r2_rejections_total += max(0, row_rej - shed_val)
        else:
            # R2 차단 메타가 없는 경우(레거시 창)에는 보수적으로 r2_shed_total에 합산하지 않음
            pass

    effective_r2_shed = r2_shed_total if r2_shed_known else rejections
    effective_non_r2_rej = non_r2_rejections_total if r2_shed_known else 0

    p95_vals = [
        val
        for val in (_float_or_none(_row_field(row, "p95_ms")) for row in rows)
        if val is not None
    ]
    p50_vals = [
        val
        for val in (_float_or_none(_row_field(row, "p50_ms")) for row in rows)
        if val is not None
    ]
    queue_vals = [
        _int_or_zero(_row_field(row, "queue_depth_max"))
        for row in rows
        if _row_field(row, "queue_depth_max") is not None
    ]
    duration_s = len(rows) * METRIC_SLOT_S
    return {
        "window_count": len(rows),
        "offered_requests": offered,
        "accepted_count": accepted,
        "valid_completed_count": completed,
        "valid_completed_per_s": round(completed / duration_s, 6) if duration_s > 0 else None,
        "rejections": rejections,
        "r2_shed_count": effective_r2_shed,
        "non_r2_rejections": effective_non_r2_rej,
        "r2_shed_known": r2_shed_known,
        "timeouts": timeouts,
        "errors": errors,
        "valid_route_rate": round(completed / offered, 6) if offered > 0 else None,
        "rejection_rate": round(rejections / offered, 6) if offered > 0 else None,
        "r2_shed_rate": round(effective_r2_shed / offered, 6) if offered > 0 else None,
        "non_r2_rejection_rate": round(effective_non_r2_rej / offered, 6) if offered > 0 else None,
        "timeout_rate": round(timeouts / offered, 6) if offered > 0 else None,
        "actual_error_rate": round(errors / offered, 6) if offered > 0 else None,
        "actual_failure_rate": round((timeouts + errors) / offered, 6) if offered > 0 else None,
        "error_rate": round((rejections + timeouts + errors) / offered, 6) if offered > 0 else None,
        "p95_ms": max(p95_vals) if p95_vals else None,
        "p50_ms": max(p50_vals) if p50_vals else None,
        "queue_depth_max": max(queue_vals) if queue_vals else None,
    }


def evaluate_r2_validation(
    metrics: Sequence[Any],
    *,
    enabled_at: datetime,
    evaluated_at: datetime,
    detection_rule: str | None = None,
    threshold_ms: float | None = None,
    incident_before_metrics: Mapping[str, Any] | None = None,
    diagnosis_input: Mapping[str, Any] | None = None,
    sustain_seconds: int = RECOVERY_SUSTAIN_SECONDS,
    max_evaluation_seconds: int | None = None,
    action_expired: bool = False,
    min_cohort_samples: int = MIN_COHORT_VALID_SAMPLES,
    worse_rate_margin: float = 0.05,
    worse_consecutive_cohorts: int = DEFAULT_WORSE_CONSECUTIVE_COHORTS,
    stabilization_seconds: int = PROVISIONAL_STABILIZATION_SECONDS,
    min_effective_valid_rate: float = MIN_EFFECTIVE_VALID_RATE,
    max_r2_shed_valid_drop: float = PROVISIONAL_MAX_R2_SHED_VALID_DROP,
    r2_shed_by_window: Mapping[int, int] | None = None,
    max_rejection_rate_allowance: float = 0.0,
    max_timeout_rate_allowance: float = 0.0,
    min_valid_rate_floor: float = 0.95,
) -> ValidationOutcome:
    """조치 활성화(`enabled_at`) 이후 완료된 10초 지표 시계열로 W48 5분 지속 회복·악화·만료를 판정한다.

    판정 우선순위:
    1. **조기 악화(`worse`)**: 조치 적용 후 최근 완료된 30초 관측창(연속 10초 창 3개, 요청 존재)에서
       장애 구간(`before`) 대비 거절률·시간 초과율이 `worse_rate_margin`(기본 +5%p) 이상 급증하거나,
       유효 완료율이 `worse_rate_margin` 이상 하락하거나, p95가 장애 구간보다 더 악화(>= 10% 상승)되면
       5분을 기다리지 않고 즉시 원복 대상(`decision="worse", stop_reason="worse"`)으로 판정한다.
    2. **5분 지속 정상 복귀(`improved`)**: 연속된 `sustain_seconds`(기본 300초 = 10초 창 30개) 구간의
       모든 30초 슬라이딩 관측창이 `유효 표본 >= 30`, `p95 <= threshold_ms`, 그리고 기준 대비
       `유효 완료율·거절률·시간 초과율 악화 없음`을 연속 만족하면 `decision="improved", stop_reason="improved"`.
    3. **시간 만료 / 효과 없음(`no_effect`)**: 조치 최대 시간 만료(`action_expired=True` 또는
       `evaluated_at - enabled_at >= max_evaluation_seconds`) 시점까지 5분 지속 복귀를 달성하지 못하면:
       - 전체 조치 후 구간이 장애 구간 대비 악화됐으면 `decision="worse", stop_reason="worse"`
       - p95 미해소·표본 부족·순간 회복 후 재악화 등 목표 미달이면 `decision="no_effect", stop_reason="time_limit"` (또는 충분한 5분 창이 모였으나 기준 미달이면 `stop_reason="no_effect"`).
    4. **진행 중(`pending`)**: 아직 악화 징후가 없고 5분 연속 관측 시간이 도래하지 않았으면 `decision="pending"`.
    """
    if sustain_seconds < COHORT_SECONDS or sustain_seconds % METRIC_SLOT_S != 0:
        raise ValueError("sustain_seconds는 30초 이상의 10초 배수여야 합니다.")

    enabled_utc = _utc(enabled_at)
    evaluated_utc = _utc(evaluated_at)
    if evaluated_utc < enabled_utc:
        raise ValueError("evaluated_at은 enabled_at 이후여야 합니다.")

    p95_limit = (
        float(threshold_ms)
        if threshold_ms is not None
        else parse_detection_threshold_ms(detection_rule, default=DEFAULT_DETECTION_P95_MS)
    )
    recovery_ref = extract_reference_rates(
        incident_before_metrics=incident_before_metrics,
        diagnosis_input=diagnosis_input,
    )
    fault_ref = extract_fault_rates(
        incident_before_metrics=incident_before_metrics,
        diagnosis_input=diagnosis_input,
    )

    slot_delta = timedelta(seconds=METRIC_SLOT_S)
    eligible = sorted(
        [
            row
            for row in metrics
            if _utc(_row_field(row, "window_at")) >= enabled_utc
            and _utc(_row_field(row, "window_at")) + slot_delta <= evaluated_utc
        ],
        key=lambda item: _utc(_row_field(item, "window_at")),
    )
    # 동일 window_at 중복 행이 있으면 마지막 행을 채택
    deduped: list[Any] = []
    for row in eligible:
        w_at = _utc(_row_field(row, "window_at"))
        if deduped and _utc(_row_field(deduped[-1], "window_at")) == w_at:
            deduped[-1] = row
        else:
            deduped.append(row)

    total_summary = _summarize_windows(deduped, r2_shed_by_window=r2_shed_by_window)
    required_slots = sustain_seconds // METRIC_SLOT_S

    # STEP 5-11: R2 실제 적용 시각(enabled_utc) 기준 초기 안정화 구간(기본 20초) 분리.
    # - 전체 서비스 통계(total_summary)에는 초기 창을 그대로 포함한다.
    # - 안정화 구간(post_stab < 30초) 동안에는 실제 안전성 위반(실제 시간 초과/오류/일반 거절 급증, 완료 0건)만 즉시 원복하고,
    #   초기 대기열 정리로 인한 일시 완료율 저하(valid_route_rate)만으로는 불필요한 worse 원복을 하지 않는다.
    # - 안정화 이후(window_at >= enabled_utc + stabilization_seconds) 완전한 30초 창부터 전체 원복 기준을 적용한다.
    stabilized_at = enabled_utc + timedelta(seconds=max(0, int(stabilization_seconds)))
    post_stab = [row for row in deduped if _utc(_row_field(row, "window_at")) >= stabilized_at]

    if len(deduped) >= MIN_ABORT_EVAL_SLOTS and len(post_stab) < MIN_ABORT_EVAL_SLOTS:
        recent_three = deduped[-MIN_ABORT_EVAL_SLOTS:]
        if _is_contiguous(recent_three, slot_delta):
            recent_summary = _summarize_windows(recent_three, r2_shed_by_window=r2_shed_by_window)
            safety_reason = _detect_actual_safety_violation(
                recent_summary,
                fault_ref=fault_ref,
                recovery_ref=recovery_ref,
                margin=worse_rate_margin,
            )
            if safety_reason is not None:
                after_payload = {
                    **total_summary,
                    "sustained_healthy_s": 0,
                    "reference_source": recovery_ref.source,
                    "assessment_state": "service_degraded",
                    "validation_detail": safety_reason,
                }
                return ValidationOutcome(
                    decision="worse",
                    stop_reason="worse",
                    rollback_required=True,
                    rollback_reason=safety_reason,
                    sustained_healthy_s=0,
                    evaluated_windows=len(deduped),
                    offered_requests=total_summary["offered_requests"],
                    valid_completed_count=total_summary["valid_completed_count"],
                    after_metrics=after_payload,
                    assessment_state="service_degraded",
                )

    # 1) 안정화 이후 최근 연속 30초(3개 창) 조기 악화(worse) 검사
    # - 안전성 위반(실제 시간 초과/오류/일반 거절 급증, 유효 완료 0건, 과도 차단)은 즉시 원복
    # - 비안전성 성능 악화는 동일 표본 중복 없이 연속 worse_consecutive_cohorts개 비중첩 30초 코호트 확인 후 원복
    if len(post_stab) >= MIN_ABORT_EVAL_SLOTS:
        recent_three = post_stab[-MIN_ABORT_EVAL_SLOTS:]
        if _is_contiguous(recent_three, slot_delta):
            recent_summary = _summarize_windows(recent_three, r2_shed_by_window=r2_shed_by_window)
            worse_match = _classify_worse_against_fault(
                recent_summary,
                fault_ref=fault_ref,
                recovery_ref=recovery_ref,
                threshold_ms=p95_limit,
                margin=worse_rate_margin,
                min_effective_valid_rate=min_effective_valid_rate,
                max_r2_shed_valid_drop=max_r2_shed_valid_drop,
            )
            if worse_match is not None:
                worse_reason, is_severe = worse_match
                confirmed = is_severe or worse_consecutive_cohorts <= 1
                required_non_overlapping = MIN_ABORT_EVAL_SLOTS * worse_consecutive_cohorts
                if not confirmed and len(post_stab) >= required_non_overlapping:
                    confirmed = True
                    for cohort_idx in range(1, worse_consecutive_cohorts):
                        end_idx = len(post_stab) - cohort_idx * MIN_ABORT_EVAL_SLOTS
                        start_idx = end_idx - MIN_ABORT_EVAL_SLOTS
                        prior_cohort = post_stab[start_idx:end_idx]
                        if not _is_contiguous(prior_cohort, slot_delta):
                            confirmed = False
                            break
                        prior_summary = _summarize_windows(prior_cohort, r2_shed_by_window=r2_shed_by_window)
                        if (
                            _classify_worse_against_fault(
                                prior_summary,
                                fault_ref=fault_ref,
                                recovery_ref=recovery_ref,
                                threshold_ms=p95_limit,
                                margin=worse_rate_margin,
                                min_effective_valid_rate=min_effective_valid_rate,
                                max_r2_shed_valid_drop=max_r2_shed_valid_drop,
                            )
                            is None
                        ):
                            confirmed = False
                            break
                if confirmed:
                    after_payload = {
                        **total_summary,
                        "sustained_healthy_s": 0,
                        "reference_source": recovery_ref.source,
                        "assessment_state": "service_degraded",
                        "validation_detail": worse_reason,
                    }
                    return ValidationOutcome(
                        decision="worse",
                        stop_reason="worse",
                        rollback_required=True,
                        rollback_reason=worse_reason,
                        sustained_healthy_s=0,
                        evaluated_windows=len(deduped),
                        offered_requests=total_summary["offered_requests"],
                        valid_completed_count=total_summary["valid_completed_count"],
                        after_metrics=after_payload,
                        assessment_state="service_degraded",
                    )

    # 2) 연속 정상 유지 구간 탐색 (10초 슬롯 시퀀스 중 모든 30초 슬라이딩 창이 정상인 최장 연속 길이)
    best_streak_slots = 0
    best_streak_rows: list[Any] = []
    last_failure_detail = "insufficient_windows"

    current_run: list[Any] = []
    for row in deduped:
        w_at = _utc(_row_field(row, "window_at"))
        if current_run and w_at - _utc(_row_field(current_run[-1], "window_at")) != slot_delta:
            current_run = [row]
        else:
            current_run.append(row)

        if len(current_run) >= COHORT_SLOTS:
            ok, detail = _cohort_healthy(
                current_run[-COHORT_SLOTS:],
                threshold_ms=p95_limit,
                recovery_ref=recovery_ref,
                min_cohort_samples=min_cohort_samples,
                max_rejection_rate_allowance=max_rejection_rate_allowance,
                max_timeout_rate_allowance=max_timeout_rate_allowance,
                min_valid_rate_floor=min_valid_rate_floor,
            )
            if not ok:
                last_failure_detail = detail
                # 마지막 창이 들어오면서 30초 코호트가 깨졌으므로 직전 2개 창만 다음 후보 시작점으로 남길 수는 없음:
                # 연속 정상 구간은 모든 포함된 30초 코호트가 정상이어야 하므로 현재 슬롯 이후부터 새로 시작한다.
                current_run = []
                continue

            if len(current_run) > best_streak_slots:
                best_streak_slots = len(current_run)
                best_streak_rows = list(current_run)

    sustained_s = best_streak_slots * METRIC_SLOT_S if best_streak_slots >= COHORT_SLOTS else 0

    # 최신 시점까지 끊기지 않고 required_slots(기본 30개 = 300초) 연속 유지되었는지 확인
    trailing_healthy = (
        len(current_run) >= required_slots
        and bool(deduped)
        and current_run[-1] is deduped[-1]
    )
    if trailing_healthy:
        recovered_rows = current_run[-required_slots:]
        recovered_summary = _summarize_windows(recovered_rows, r2_shed_by_window=r2_shed_by_window)
        # STEP 5-12: 장애 종료 후 R2가 뒤늦게 적용되어 실제 보호 차단·부하 완화 근거가 없는 경우를
        # 조치 기반 복구 성공(action_assisted_recovery)과 분리한다.
        first_30s = deduped[:COHORT_SLOTS]
        first_30s_summary = _summarize_windows(first_30s, r2_shed_by_window=r2_shed_by_window) if first_30s else {}
        first_p95 = _float_or_none(first_30s_summary.get("p95_ms"))
        r2_engaged = (
            _int_or_zero(total_summary.get("r2_shed_count")) > 0
            or (first_p95 is not None and first_p95 > p95_limit)
        )
        recovery_kind = "action_assisted_recovery" if r2_engaged else "unclear_causality_post_fault_r2"
        after_payload = {
            **recovered_summary,
            "sustained_healthy_s": len(recovered_rows) * METRIC_SLOT_S,
            "reference_source": recovery_ref.source,
            "assessment_state": "normal_recovered",
            "recovery_kind": recovery_kind,
            "validation_detail": "sustained_5m_healthy",
        }
        return ValidationOutcome(
            decision="improved",
            stop_reason="improved",
            rollback_required=False,
            rollback_reason=None,
            sustained_healthy_s=len(recovered_rows) * METRIC_SLOT_S,
            evaluated_windows=len(deduped),
            offered_requests=recovered_summary["offered_requests"],
            valid_completed_count=recovered_summary["valid_completed_count"],
            after_metrics=after_payload,
            assessment_state="normal_recovered",
        )

    elapsed_s = (evaluated_utc - enabled_utc).total_seconds()
    budget_exhausted = action_expired or (
        max_evaluation_seconds is not None and elapsed_s >= max_evaluation_seconds
    )

    if budget_exhausted:
        overall_worse = _detect_worse_against_fault(
            total_summary,
            fault_ref=fault_ref,
            recovery_ref=recovery_ref,
            threshold_ms=p95_limit,
            margin=worse_rate_margin,
            min_effective_valid_rate=min_effective_valid_rate,
        )
        if overall_worse is not None:
            return ValidationOutcome(
                decision="worse",
                stop_reason="worse",
                rollback_required=True,
                rollback_reason=overall_worse,
                sustained_healthy_s=sustained_s,
                evaluated_windows=len(deduped),
                offered_requests=total_summary["offered_requests"],
                valid_completed_count=total_summary["valid_completed_count"],
                after_metrics={
                    **total_summary,
                    "sustained_healthy_s": sustained_s,
                    "reference_source": recovery_ref.source,
                    "assessment_state": "service_degraded",
                    "validation_detail": overall_worse,
                },
                assessment_state="service_degraded",
            )

        # 5분 분량의 창(>= required_slots)이 모두 관측되었는데도 정상 기준을 못 넘긴 경우는 no_effect,
        # 창 자체가 부족하거나 제한 시간 만료로 중단된 경우는 time_limit로 구분 기록한다.
        stop: StopReason = "no_effect" if len(deduped) >= required_slots and not action_expired else "time_limit"
        reason_text = (
            f"조치 제한 시간 만료({last_failure_detail})"
            if stop == "time_limit"
            else f"5분 연속 정상 복귀 기준 미달({last_failure_detail})"
        )
        pending_state = _assess_pending_state(
            deduped,
            slot_delta=slot_delta,
            fault_ref=fault_ref,
            recovery_ref=recovery_ref,
            threshold_ms=p95_limit,
            margin=worse_rate_margin,
            min_effective_valid_rate=min_effective_valid_rate,
            max_r2_shed_valid_drop=max_r2_shed_valid_drop,
            r2_shed_by_window=r2_shed_by_window,
        )
        return ValidationOutcome(
            decision="no_effect",
            stop_reason=stop,
            rollback_required=True,
            rollback_reason=reason_text,
            sustained_healthy_s=sustained_s,
            evaluated_windows=len(deduped),
            offered_requests=total_summary["offered_requests"],
            valid_completed_count=total_summary["valid_completed_count"],
            after_metrics={
                **total_summary,
                "sustained_healthy_s": sustained_s,
                "reference_source": recovery_ref.source,
                "assessment_state": pending_state,
                "validation_detail": last_failure_detail,
            },
            assessment_state=pending_state,
        )

    pending_state = _assess_pending_state(
        deduped,
        slot_delta=slot_delta,
        fault_ref=fault_ref,
        recovery_ref=recovery_ref,
        threshold_ms=p95_limit,
        margin=worse_rate_margin,
        min_effective_valid_rate=min_effective_valid_rate,
        max_r2_shed_valid_drop=max_r2_shed_valid_drop,
        r2_shed_by_window=r2_shed_by_window,
    )
    return ValidationOutcome(
        decision="pending",
        stop_reason=None,
        rollback_required=False,
        rollback_reason=None,
        sustained_healthy_s=sustained_s,
        evaluated_windows=len(deduped),
        offered_requests=total_summary["offered_requests"],
        valid_completed_count=total_summary["valid_completed_count"],
        after_metrics={
            **total_summary,
            "sustained_healthy_s": sustained_s,
            "reference_source": recovery_ref.source,
            "assessment_state": pending_state,
            "validation_detail": last_failure_detail,
        },
        assessment_state=pending_state,
    )


def _is_contiguous(rows: Sequence[Any], slot_delta: timedelta) -> bool:
    return all(
        _utc(_row_field(rows[idx], "window_at")) - _utc(_row_field(rows[idx - 1], "window_at")) == slot_delta
        for idx in range(1, len(rows))
    )


def _is_p95_improved(
    p95_ms: float | None,
    *,
    fault_ref: ReferenceRates,
    threshold_ms: float,
) -> bool:
    if p95_ms is None:
        return False
    if p95_ms <= threshold_ms:
        return True
    if fault_ref.p95_ms is not None and p95_ms <= fault_ref.p95_ms * 0.85:
        return True
    return False


def _assess_pending_state(
    deduped: Sequence[Any],
    *,
    slot_delta: timedelta,
    fault_ref: ReferenceRates,
    recovery_ref: ReferenceRates,
    threshold_ms: float,
    margin: float,
    min_effective_valid_rate: float,
    max_r2_shed_valid_drop: float = PROVISIONAL_MAX_R2_SHED_VALID_DROP,
    r2_shed_by_window: Mapping[int, int] | None = None,
) -> AssessmentState:
    if len(deduped) < MIN_ABORT_EVAL_SLOTS:
        return "insufficient_evidence"
    recent = deduped[-MIN_ABORT_EVAL_SLOTS:]
    if not _is_contiguous(recent, slot_delta):
        return "insufficient_evidence"
    summary = _summarize_windows(recent, r2_shed_by_window=r2_shed_by_window)
    offered = _int_or_zero(summary.get("offered_requests"))
    completed = _int_or_zero(summary.get("valid_completed_count"))
    if offered < MIN_COHORT_VALID_SAMPLES or completed <= 0:
        return "insufficient_evidence"
    if (
        _classify_worse_against_fault(
            summary,
            fault_ref=fault_ref,
            recovery_ref=recovery_ref,
            threshold_ms=threshold_ms,
            margin=margin,
            min_effective_valid_rate=min_effective_valid_rate,
            max_r2_shed_valid_drop=max_r2_shed_valid_drop,
        )
        is not None
    ):
        return "service_degraded"
    valid_rate = _float_or_none(summary.get("valid_route_rate"))
    p95_ms = _float_or_none(summary.get("p95_ms"))
    if (
        valid_rate is not None
        and valid_rate >= min_effective_valid_rate
        and _is_p95_improved(p95_ms, fault_ref=fault_ref, threshold_ms=threshold_ms)
    ):
        return "protection_effective"
    return "insufficient_evidence"


def _classify_worse_against_fault(
    summary: Mapping[str, Any],
    *,
    fault_ref: ReferenceRates,
    recovery_ref: ReferenceRates,
    threshold_ms: float,
    margin: float,
    min_effective_valid_rate: float = MIN_EFFECTIVE_VALID_RATE,
    max_r2_shed_valid_drop: float = PROVISIONAL_MAX_R2_SHED_VALID_DROP,
) -> tuple[str, bool] | None:
    """조치 후 실제 서비스 악화 여부와 안전성 위반 즉시 원복 여부를 반환한다.

    반환값: `(사유, is_severe_safety_violation)` 또는 `None`.
    - R2의 의도적 차단(`r2_shed_rate`) 증가만으로는 `worse`를 판정하지 않는다.
    - 일반 HTTP 429/시스템 거절(`non_r2_rejection_rate`) 급증, 실제 처리 시간 초과율(`timeout_rate`) 급증,
      실제 오류율(`actual_error_rate`) 급증, 유효 완료 0건, 과도 차단(`valid_route_rate < min_effective_valid_rate`
      또는 `base_valid - valid_rate > max_r2_shed_valid_drop`)은 즉시 원복 대상이다.
    - p95 악화 또는 R2 보호 효과 없는 유효 완료율 하락은 비중첩 연속 관측 조건을 거쳐 원복한다.
    """
    offered = _int_or_zero(summary.get("offered_requests"))
    if offered < MIN_COHORT_VALID_SAMPLES:
        return None

    completed = _int_or_zero(summary.get("valid_completed_count"))
    if completed == 0:
        return "R2 적용 후 유효 완료 건수 0건(서비스 중단)", True

    r2_shed_rate = _float_or_none(summary.get("r2_shed_rate"))
    rej_rate = _float_or_none(summary.get("rejection_rate")) or 0.0
    if r2_shed_rate is None:
        r2_shed_rate = rej_rate
    non_r2_rej_rate = _float_or_none(summary.get("non_r2_rejection_rate")) or 0.0
    to_rate = _float_or_none(summary.get("timeout_rate")) or 0.0
    actual_err_rate = _float_or_none(summary.get("actual_error_rate"))
    if actual_err_rate is None and offered > 0:
        actual_err_rate = _int_or_zero(summary.get("errors")) / offered
    actual_err_rate = actual_err_rate or 0.0
    valid_rate = _float_or_none(summary.get("valid_route_rate"))
    p95_ms = _float_or_none(summary.get("p95_ms"))

    base_rej = (
        fault_ref.rejection_rate
        if fault_ref.rejection_rate is not None
        else (recovery_ref.rejection_rate if recovery_ref.rejection_rate is not None else 0.0)
    )
    if non_r2_rej_rate - base_rej > margin + RATE_EPSILON:
        return f"R2 적용 후 일반 시스템 거절률 증가({base_rej:.3f} -> {non_r2_rej_rate:.3f})", True

    base_to = (
        fault_ref.timeout_rate
        if fault_ref.timeout_rate is not None
        else (recovery_ref.timeout_rate if recovery_ref.timeout_rate is not None else 0.0)
    )
    if to_rate - base_to > margin + RATE_EPSILON:
        return f"R2 적용 후 실제 처리 시간 초과율 증가({base_to:.3f} -> {to_rate:.3f})", True

    base_actual_err = (
        fault_ref.actual_error_rate
        if fault_ref.actual_error_rate is not None
        else (recovery_ref.actual_error_rate if recovery_ref.actual_error_rate is not None else 0.0)
    )
    if actual_err_rate - base_actual_err > margin + RATE_EPSILON:
        return f"R2 적용 후 실제 오류율 증가({base_actual_err:.3f} -> {actual_err_rate:.3f})", True

    if valid_rate is not None and valid_rate + RATE_EPSILON < min_effective_valid_rate:
        return f"R2 적용 후 유효 완료율 최소 하한 미달({valid_rate:.3f} < {min_effective_valid_rate:.2f})", True

    base_valid = (
        fault_ref.valid_completed_rate
        if fault_ref.valid_completed_rate is not None
        else recovery_ref.valid_completed_rate
    )
    if (
        valid_rate is not None
        and base_valid is not None
        and base_valid - valid_rate > max_r2_shed_valid_drop + RATE_EPSILON
    ):
        return f"R2 적용 후 유효 완료율 과도 하락({base_valid:.3f} -> {valid_rate:.3f})", True

    if (
        p95_ms is not None
        and fault_ref.p95_ms is not None
        and p95_ms > max(threshold_ms, fault_ref.p95_ms * 1.15)
    ):
        return f"R2 적용 후 완료 지연 p95 악화({fault_ref.p95_ms:.0f}ms -> {p95_ms:.0f}ms)", False

    if valid_rate is not None and base_valid is not None and base_valid - valid_rate > margin + RATE_EPSILON:
        p95_improved = _is_p95_improved(p95_ms, fault_ref=fault_ref, threshold_ms=threshold_ms)
        intentional_shed = r2_shed_rate > base_rej + RATE_EPSILON
        if not (p95_improved and intentional_shed and valid_rate >= min_effective_valid_rate):
            return f"R2 적용 후 유효 완료율 하락({base_valid:.3f} -> {valid_rate:.3f})", False

    return None


def _detect_actual_safety_violation(
    summary: Mapping[str, Any],
    *,
    fault_ref: ReferenceRates,
    recovery_ref: ReferenceRates,
    margin: float,
) -> str | None:
    """안정화 구간에서도 즉시 원복해야 하는 실제 안전성 위반(완료 0건·실제 시간 초과·실제 오류·일반 거절 급증)을 검사한다."""
    offered = _int_or_zero(summary.get("offered_requests"))
    if offered < MIN_COHORT_VALID_SAMPLES:
        return None
    if _int_or_zero(summary.get("valid_completed_count")) == 0:
        return "R2 적용 후 유효 완료 건수 0건(서비스 중단)"
    non_r2_rej_rate = _float_or_none(summary.get("non_r2_rejection_rate")) or 0.0
    to_rate = _float_or_none(summary.get("timeout_rate")) or 0.0
    actual_err_rate = _float_or_none(summary.get("actual_error_rate"))
    if actual_err_rate is None and offered > 0:
        actual_err_rate = _int_or_zero(summary.get("errors")) / offered
    actual_err_rate = actual_err_rate or 0.0

    base_rej = (
        fault_ref.rejection_rate
        if fault_ref.rejection_rate is not None
        else (recovery_ref.rejection_rate if recovery_ref.rejection_rate is not None else 0.0)
    )
    if non_r2_rej_rate - base_rej > margin + RATE_EPSILON:
        return f"R2 적용 후 일반 시스템 거절률 증가({base_rej:.3f} -> {non_r2_rej_rate:.3f})"

    base_to = (
        fault_ref.timeout_rate
        if fault_ref.timeout_rate is not None
        else (recovery_ref.timeout_rate if recovery_ref.timeout_rate is not None else 0.0)
    )
    if to_rate - base_to > margin + RATE_EPSILON:
        return f"R2 적용 후 실제 처리 시간 초과율 증가({base_to:.3f} -> {to_rate:.3f})"

    base_actual_err = (
        fault_ref.actual_error_rate
        if fault_ref.actual_error_rate is not None
        else (recovery_ref.actual_error_rate if recovery_ref.actual_error_rate is not None else 0.0)
    )
    if actual_err_rate - base_actual_err > margin + RATE_EPSILON:
        return f"R2 적용 후 실제 오류율 증가({base_actual_err:.3f} -> {actual_err_rate:.3f})"

    return None


def evaluate_deferred_incident_recovery(
    metrics: Sequence[Any],
    *,
    since_at: datetime,
    evaluated_at: datetime,
    detection_rule: str | None = None,
    threshold_ms: float | None = None,
    incident_before_metrics: Mapping[str, Any] | None = None,
    sustain_seconds: int = RECOVERY_SUSTAIN_SECONDS,
    min_cohort_samples: int = MIN_COHORT_VALID_SAMPLES,
    max_rejection_rate_allowance: float = 0.0,
    max_timeout_rate_allowance: float = 0.0,
    min_valid_rate_floor: float = 0.95,
) -> ValidationOutcome:
    """STEP 5-11: 복구 조치 없이 보류된 사건의 5분 연속 자연 정상 복귀 여부를 판정한다.

    - 관측 창 누락, 표본 부족(< 30), 장애 재발 시 정상 유지 시간을 누적하지 않고 초기화한다.
    - 최신 시점까지 5분(300초 = 연속 10초 창 30개) 연속 정상 기준을 충족할 때만
      `decision="improved"`, `after_metrics["recovery_kind"]="natural_recovery_without_action"`을 반환한다.
    """
    if sustain_seconds < COHORT_SECONDS or sustain_seconds % METRIC_SLOT_S != 0:
        raise ValueError("sustain_seconds는 30초 이상의 10초 배수여야 합니다.")

    since_utc = _utc(since_at)
    evaluated_utc = _utc(evaluated_at)
    p95_limit = (
        float(threshold_ms)
        if threshold_ms is not None
        else parse_detection_threshold_ms(detection_rule, default=DEFAULT_DETECTION_P95_MS)
    )
    recovery_ref = extract_reference_rates(incident_before_metrics=incident_before_metrics)
    slot_delta = timedelta(seconds=METRIC_SLOT_S)
    eligible = sorted(
        [
            row
            for row in metrics
            if _utc(_row_field(row, "window_at")) >= since_utc
            and _utc(_row_field(row, "window_at")) + slot_delta <= evaluated_utc
        ],
        key=lambda item: _utc(_row_field(item, "window_at")),
    )
    deduped: list[Any] = []
    for row in eligible:
        w_at = _utc(_row_field(row, "window_at"))
        if deduped and _utc(_row_field(deduped[-1], "window_at")) == w_at:
            deduped[-1] = row
        else:
            deduped.append(row)

    total_summary = _summarize_windows(deduped)
    required_slots = sustain_seconds // METRIC_SLOT_S
    best_streak_slots = 0
    last_failure_detail = "insufficient_windows"
    current_run: list[Any] = []
    for row in deduped:
        w_at = _utc(_row_field(row, "window_at"))
        if current_run and w_at - _utc(_row_field(current_run[-1], "window_at")) != slot_delta:
            current_run = [row]
        else:
            current_run.append(row)
        if len(current_run) >= COHORT_SLOTS:
            ok, detail = _cohort_healthy(
                current_run[-COHORT_SLOTS:],
                threshold_ms=p95_limit,
                recovery_ref=recovery_ref,
                min_cohort_samples=min_cohort_samples,
                max_rejection_rate_allowance=max_rejection_rate_allowance,
                max_timeout_rate_allowance=max_timeout_rate_allowance,
                min_valid_rate_floor=min_valid_rate_floor,
            )
            if not ok:
                last_failure_detail = detail
                current_run = []
                continue
            if len(current_run) > best_streak_slots:
                best_streak_slots = len(current_run)

    sustained_s = best_streak_slots * METRIC_SLOT_S if best_streak_slots >= COHORT_SLOTS else 0
    trailing_healthy = (
        len(current_run) >= required_slots
        and bool(deduped)
        and current_run[-1] is deduped[-1]
    )
    if trailing_healthy:
        recovered_rows = current_run[-required_slots:]
        recovered_summary = _summarize_windows(recovered_rows)
        after_payload = {
            **recovered_summary,
            "sustained_healthy_s": len(recovered_rows) * METRIC_SLOT_S,
            "reference_source": recovery_ref.source,
            "assessment_state": "normal_recovered",
            "recovery_kind": "natural_recovery_without_action",
            "close_reason": "natural_recovery_5m_without_action",
            "validation_detail": "sustained_5m_natural_recovery",
        }
        return ValidationOutcome(
            decision="improved",
            stop_reason="improved",
            rollback_required=False,
            rollback_reason=None,
            sustained_healthy_s=len(recovered_rows) * METRIC_SLOT_S,
            evaluated_windows=len(deduped),
            offered_requests=recovered_summary["offered_requests"],
            valid_completed_count=recovered_summary["valid_completed_count"],
            after_metrics=after_payload,
            assessment_state="normal_recovered",
        )

    return ValidationOutcome(
        decision="pending",
        stop_reason=None,
        rollback_required=False,
        rollback_reason=None,
        sustained_healthy_s=sustained_s,
        evaluated_windows=len(deduped),
        offered_requests=total_summary["offered_requests"],
        valid_completed_count=total_summary["valid_completed_count"],
        after_metrics={
            **total_summary,
            "sustained_healthy_s": sustained_s,
            "reference_source": recovery_ref.source,
            "assessment_state": "insufficient_evidence",
            "recovery_kind": "natural_recovery_without_action",
            "validation_detail": last_failure_detail,
        },
        assessment_state="insufficient_evidence",
    )


def _detect_worse_against_fault(
    summary: Mapping[str, Any],
    *,
    fault_ref: ReferenceRates,
    recovery_ref: ReferenceRates,
    threshold_ms: float,
    margin: float,
    min_effective_valid_rate: float = MIN_EFFECTIVE_VALID_RATE,
) -> str | None:
    """조치 후 실제 서비스 악화 여부(`worse`)를 판정한다."""
    match = _classify_worse_against_fault(
        summary,
        fault_ref=fault_ref,
        recovery_ref=recovery_ref,
        threshold_ms=threshold_ms,
        margin=margin,
        min_effective_valid_rate=min_effective_valid_rate,
    )
    return match[0] if match is not None else None
