"""STEP 5-6: R2 복구 효과 평가 및 원복 기준 개선 격리 검증 시험."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from api.healing.metrics import aggregate
from api.healing.validation import (
    MIN_EFFECTIVE_VALID_RATE,
    evaluate_r2_validation,
)
from api.schemas.healing import RouteMetricInput


def _t(offset_s: int) -> datetime:
    return datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)


def _metric(
    offset_s: int,
    *,
    offered: int = 88,
    valid: int = 70,
    rejections: int = 18,
    timeouts: int = 0,
    errors: int = 0,
    p95_ms: float | None = 2600.0,
) -> RouteMetricInput:
    accepted = max(0, offered - rejections - timeouts - errors)
    return RouteMetricInput(
        phase="live",
        window_at=_t(offset_s),
        offered_requests=offered,
        accepted_count=accepted,
        valid_completed_count=valid,
        rejections=rejections,
        timeouts=timeouts,
        errors=errors,
        unique_route_keys=valid,
        backend_execution_count=valid,
        shared_request_count=0,
        cache_hits=0,
        p50_ms=1200.0 if p95_ms is not None else None,
        p95_ms=p95_ms,
        internal_p95_ms=p95_ms,
        upstream_p95_ms=55.0,
        is_mock=False,
    )


def _b1_before_snapshot() -> dict:
    """태경님 B1 시범 시험 기준: 장애 30초 구간 p95 9,000ms, 시간 초과 0%, 유효 완료율 100%."""
    return {
        "detection": {"p95_ms": 9000.0, "sample_count": 260, "sample_status": "valid", "upstream_status": "normal"},
        "metrics_baseline": {
            "offered_requests": 260,
            "valid_route_rate": 1.0,
            "rejection_rate": 0.0,
            "timeout_rate": 0.0,
            "error_rate": 0.0,
            "p95_ms": 400.0,
        },
        "metrics_before": {
            "offered_requests": 260,
            "valid_route_rate": 1.0,
            "rejection_rate": 0.0,
            "timeout_rate": 0.0,
            "error_rate": 0.0,
            "p95_ms": 9000.0,
        },
    }


def test_metrics_aggregate_separates_r2_queue_timeout_from_actual_timeout() -> None:
    """R2 의도적 대기 초과(HTTP 504 + rejected=True)는 rejections/r2_queue_timeouts로,
    실제 처리 시간 초과(HTTP 504 + rejected=False)는 timeouts로 분리 집계된다."""
    start = 1_760_000_000
    events = {
        "observed": True,
        # 1) 정상 유효 완료
        "req1:offer:a": {"at": start + 1.0},
        "req1:result:b": {"status": "ready", "valid": True, "ms": 1200.0},
        "req1:response:c": {"status": 200, "ms": 1200.0, "rejected": False, "r2_shed_reason": None},
        # 2) R2 의도적 대기 시간 초과 차단 (HTTP 504, rejected=True)
        "req2:offer:a": {"at": start + 2.0},
        "req2:result:b": {"status": "rejected", "reason": "r2_queue_timeout", "valid": False, "ms": 2010.0},
        "req2:response:c": {"status": 504, "ms": 2015.0, "rejected": True, "r2_shed_reason": "r2_queue_timeout"},
        # 3) R2 의도적 대기열 포화 차단 (HTTP 503, rejected=True)
        "req3:offer:a": {"at": start + 3.0},
        "req3:result:b": {"status": "rejected", "reason": "r2_queue_full", "valid": False, "ms": 5.0},
        "req3:response:c": {"status": 503, "ms": 6.0, "rejected": True, "r2_shed_reason": "r2_queue_full"},
        # 4) 실제 처리 시간 초과 (HTTP 504, rejected=False)
        "req4:offer:a": {"at": start + 4.0},
        "req4:response:c": {"status": 504, "ms": 10050.0, "rejected": False, "r2_shed_reason": None},
    }
    window = aggregate(start, events, [])
    assert window is not None
    assert window.metric.offered_requests == 4
    assert window.metric.valid_completed_count == 1
    assert window.metric.rejections == 2
    assert window.metric.timeouts == 1
    assert window.metric.errors == 0
    assert window.r2_shed_count == 2
    assert window.r2_queue_timeouts == 1
    assert window.r2_overloaded == 1


def test_metrics_aggregate_returns_none_on_incomplete_request() -> None:
    """미완료 요청(offer만 있고 response 누락)이 있는 창은 왜곡 방지를 위해 None을 반환한다."""
    start = 1_760_000_000
    events = {
        "observed": True,
        "req1:offer:a": {"at": start + 1.0},
    }
    assert aggregate(start, events, []) is None


def test_b1_intentional_r2_shedding_prevents_false_worse_rollback() -> None:
    """B1 시나리오: R2 적용 후 p95 9s -> 2.6s 개선, 유효 완료율 ~80%, 의도적 차단 ~20%,
    실제 시간 초과 0%일 때 불필요한 worse 원복 없이 protection_effective 상태를 유지한다."""
    metrics = [_metric(offset, offered=88, valid=70, rejections=18, timeouts=0, p95_ms=2600.0) for offset in (0, 10, 20, 30, 40)]
    outcome = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(50),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert outcome.decision == "pending"
    assert outcome.rollback_required is False
    assert outcome.assessment_state == "protection_effective"
    assert outcome.after_metrics["assessment_state"] == "protection_effective"
    assert outcome.after_metrics["r2_shed_rate"] == pytest.approx(18 / 88, abs=1e-4)
    assert outcome.after_metrics["valid_route_rate"] == pytest.approx(70 / 88, abs=1e-4)
    assert outcome.after_metrics["valid_completed_per_s"] == pytest.approx(7.0, abs=1e-4)


def test_actual_timeout_surge_triggers_immediate_worse_rollback() -> None:
    """실제 처리 시간 초과율 급증은 안전성 위반으로 즉시 worse 원복한다."""
    metrics = [_metric(offset, offered=80, valid=55, rejections=5, timeouts=20, p95_ms=2800.0) for offset in (0, 10, 20)]
    outcome = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(30),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert outcome.decision == "worse"
    assert outcome.rollback_required is True
    assert outcome.assessment_state == "service_degraded"
    assert outcome.rollback_reason is not None and "시간 초과율" in outcome.rollback_reason


def test_actual_error_surge_triggers_immediate_worse_rollback() -> None:
    """실제 처리 오류율 급증은 즉시 worse 원복한다."""
    metrics = [_metric(offset, offered=80, valid=60, rejections=0, timeouts=0, errors=20, p95_ms=2200.0) for offset in (0, 10, 20)]
    outcome = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(30),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert outcome.decision == "worse"
    assert outcome.rollback_required is True
    assert outcome.assessment_state == "service_degraded"


def test_overshedding_low_p95_is_not_success_and_rolls_back() -> None:
    """과도한 차단(유효 완료율 < 하한)으로 p95만 낮아진 경우는 안정화 이후 성공이 아니라 즉시 원복한다."""
    metrics = [_metric(offset, offered=100, valid=40, rejections=60, timeouts=0, p95_ms=1100.0) for offset in (0, 10, 20, 30, 40)]
    outcome = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(50),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
        min_effective_valid_rate=MIN_EFFECTIVE_VALID_RATE,
    )
    assert outcome.decision == "worse"
    assert outcome.rollback_required is True
    assert outcome.assessment_state == "service_degraded"


def test_insufficient_samples_and_window_gap_safely_defer() -> None:
    """표본 부족 및 관측 창 불일치(간격) 시 원복하거나 성공 판정하지 않고 안전하게 보류한다."""
    sparse = [_metric(offset, offered=5, valid=4, rejections=1, p95_ms=2000.0) for offset in (0, 10, 20)]
    res_sparse = evaluate_r2_validation(
        sparse,
        enabled_at=_t(0),
        evaluated_at=_t(30),
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert res_sparse.decision == "pending"
    assert res_sparse.assessment_state == "insufficient_evidence"

    gapped = [
        _metric(0, offered=80, valid=70, rejections=10, p95_ms=2500.0),
        _metric(20, offered=80, valid=70, rejections=10, p95_ms=2500.0),
        _metric(30, offered=80, valid=70, rejections=10, p95_ms=2500.0),
    ]
    res_gap = evaluate_r2_validation(
        gapped,
        enabled_at=_t(0),
        evaluated_at=_t(40),
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert res_gap.decision == "pending"
    assert res_gap.assessment_state == "insufficient_evidence"


def test_transient_p95_spike_does_not_immediately_rollback_until_consecutive() -> None:
    """일시적 1회 30초 p95 변동으로는 즉시 원복하지 않고,
    동일 표본 중복 없는 연속 2개 30초 코호트(60초 = 6개 창) 악화 시 원복한다."""
    # 첫 30초~50초(비중첩 2코호트 미달) p95 악화 -> 아직 pending
    single_spike = [_metric(offset, offered=80, valid=75, rejections=5, p95_ms=11000.0) for offset in (0, 10, 20, 30)]
    res_once = evaluate_r2_validation(
        single_spike,
        enabled_at=_t(0),
        evaluated_at=_t(40),
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert res_once.decision == "pending"
    assert res_once.rollback_required is False

    # 안정화(20초) 이후 60초(비중첩 2개 30초 코호트: [20,30,40] 및 [50,60,70]) 지속 악화 시 원복
    sustained_spike = [_metric(offset, offered=80, valid=75, rejections=5, p95_ms=11000.0) for offset in (0, 10, 20, 30, 40, 50, 60, 70)]
    res_twice = evaluate_r2_validation(
        sustained_spike,
        enabled_at=_t(0),
        evaluated_at=_t(80),
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert res_twice.decision == "worse"
    assert res_twice.rollback_required is True
    assert res_twice.assessment_state == "service_degraded"


def test_counterexample_valid_rate_100_to_51_with_p95_9s_to_2s_rolls_back() -> None:
    """STEP 5-6-1 반례: p95가 9초 -> 2초로 개선되어도 안정화 이후 유효 완료율이 100% -> 51%로 급락하면
    보호 효과로 오판하지 않고 즉시 worse 원복한다."""
    metrics = [_metric(offset, offered=100, valid=51, rejections=49, timeouts=0, p95_ms=2000.0) for offset in (0, 10, 20, 30, 40)]
    outcome = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(50),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert outcome.decision == "worse"
    assert outcome.rollback_required is True
    assert outcome.assessment_state == "service_degraded"


def test_general_429_rejection_separated_from_r2_shed_triggers_immediate_worse() -> None:
    """STEP 5-6-1: DB 조회 후 r2_shed_by_window로 보강된 일반 HTTP 429/시스템 거절(non_r2_rejections) 증가는
    R2 의도적 차단 예외를 적용받지 않고 즉시 worse 원복한다."""
    metrics = [_metric(offset, offered=100, valid=80, rejections=20, timeouts=0, p95_ms=2200.0) for offset in (0, 10, 20)]
    # 20건 거절 중 R2 의도적 차단은 0건, 일반 시스템 거절이 20건인 경우
    r2_shed_map = {int(_t(offset).timestamp()): 0 for offset in (0, 10, 20)}
    outcome = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(30),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
        r2_shed_by_window=r2_shed_map,
    )
    assert outcome.decision == "worse"
    assert outcome.rollback_required is True
    assert outcome.rollback_reason is not None and "일반 시스템 거절률" in outcome.rollback_reason


def test_six_minute_expiry_with_ongoing_fault_rolls_back_as_time_limit() -> None:
    """STEP 5-6-1: 최대 적용 시간 6분 만료 시 장애가 지속(R2 차단 20% 유지)되면
    정상 복귀(improved)로 오판하지 않고 time_limit으로 원복한다."""
    metrics_6m = [_metric(i * 10, offered=88, valid=70, rejections=18, p95_ms=2600.0) for i in range(36)]
    outcome = evaluate_r2_validation(
        metrics_6m,
        enabled_at=_t(0),
        evaluated_at=_t(360),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
        action_expired=True,
    )
    assert outcome.decision == "no_effect"
    assert outcome.stop_reason == "time_limit"
    assert outcome.rollback_required is True
    assert outcome.assessment_state == "protection_effective"


def test_protection_effective_distinguished_from_5m_normal_recovery() -> None:
    """R2 차단 중에는 5분이 지나도 정상 복귀(improved)로 판정하지 않으며,
    과부하 해소 후 차단 0%·정상 p95가 5분 연속 유지될 때만 normal_recovered로 확정한다."""
    # 5분 동안 R2 차단 20% 유지 -> improved가 아님
    shedding_5m = [_metric(i * 10, offered=88, valid=70, rejections=18, p95_ms=2600.0) for i in range(30)]
    res_shed = evaluate_r2_validation(
        shedding_5m,
        enabled_at=_t(0),
        evaluated_at=_t(300),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert res_shed.decision == "pending"
    assert res_shed.assessment_state == "protection_effective"

    # 이후 과부하가 해소되어 5분 연속 정상(차단 0%, 유효 완료율 100%, p95 450ms) -> improved
    healthy_5m = [_metric((30 + i) * 10, offered=60, valid=60, rejections=0, p95_ms=450.0) for i in range(30)]
    res_recovered = evaluate_r2_validation(
        shedding_5m + healthy_5m,
        enabled_at=_t(0),
        evaluated_at=_t(600),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before_snapshot(),
    )
    assert res_recovered.decision == "improved"
    assert res_recovered.stop_reason == "improved"
    assert res_recovered.rollback_required is False
    assert res_recovered.assessment_state == "normal_recovered"
    assert res_recovered.sustained_healthy_s == 300
