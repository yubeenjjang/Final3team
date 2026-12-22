"""STEP 5-11: R2 초기 안정화 구간 분리 및 보류 사건 5분 자연 정상 복귀 종료 검증."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from api.healing.validation import (
    PROVISIONAL_STABILIZATION_SECONDS,
    evaluate_deferred_incident_recovery,
    evaluate_r2_validation,
)
from api.schemas.healing import RouteMetricInput


def _t(offset_s: int) -> datetime:
    return datetime(2026, 12, 17, 13, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)


def _metric(
    offset_s: int,
    *,
    offered: int = 88,
    valid: int = 71,
    rejections: int = 17,
    timeouts: int = 0,
    errors: int = 0,
    p95_ms: float | None = 2500.0,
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
        p50_ms=1100.0 if p95_ms is not None else None,
        p95_ms=p95_ms,
        internal_p95_ms=p95_ms,
        upstream_p95_ms=55.0,
        is_mock=False,
    )


def _b1_before() -> dict:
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


def test_b1_initial_20s_drain_does_not_trigger_false_worse_rollback() -> None:
    """태경님 B1 실측 패턴: 초기 10~20초 대기열 정리(35/88, 60/88 -> 첫 30초 0.638) 후
    안정 구간 71/88(~0.81), p95 2.5초일 때 불필요한 worse 원복을 방지하고
    전체 통계(total_summary)에는 초기 요청도 그대로 포함한다."""
    # 초기 30초 평가 시점 (t=30s): 0s(35/88), 10s(60/88), 20s(71/88) -> 합계 166/264 = 0.629 < 0.70
    early_30s = [
        _metric(0, offered=88, valid=35, rejections=53, p95_ms=2600.0),
        _metric(10, offered=88, valid=60, rejections=28, p95_ms=2500.0),
        _metric(20, offered=88, valid=71, rejections=17, p95_ms=2500.0),
    ]
    res_early = evaluate_r2_validation(
        early_30s,
        enabled_at=_t(0),
        evaluated_at=_t(30),
        incident_before_metrics=_b1_before(),
        stabilization_seconds=PROVISIONAL_STABILIZATION_SECONDS,
    )
    assert res_early.decision == "pending"
    assert res_early.rollback_required is False
    # 초기 요청도 전체 서비스 통계에서 제외되지 않음
    assert res_early.offered_requests == 264
    assert res_early.valid_completed_count == 166

    # 안정화 이후 완전한 30초 창(20s, 30s, 40s) 모두 ~0.81 -> protection_effective 유지
    steady = [
        *early_30s,
        _metric(30, offered=88, valid=71, rejections=17, p95_ms=2500.0),
        _metric(40, offered=88, valid=72, rejections=16, p95_ms=2450.0),
    ]
    res_steady = evaluate_r2_validation(
        steady,
        enabled_at=_t(0),
        evaluated_at=_t(50),
        incident_before_metrics=_b1_before(),
        stabilization_seconds=PROVISIONAL_STABILIZATION_SECONDS,
    )
    assert res_steady.decision == "pending"
    assert res_steady.rollback_required is False
    assert res_steady.assessment_state == "protection_effective"
    assert res_steady.offered_requests == 440


def test_stabilization_window_still_rolls_back_on_actual_safety_violation() -> None:
    """안정화 구간(초기 20초)이라도 실제 처리 시간 초과 급증 시 즉시 worse 원복한다."""
    metrics = [
        _metric(0, offered=88, valid=50, rejections=10, timeouts=28, p95_ms=2600.0),
        _metric(10, offered=88, valid=50, rejections=10, timeouts=28, p95_ms=2600.0),
        _metric(20, offered=88, valid=50, rejections=10, timeouts=28, p95_ms=2600.0),
    ]
    res = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(30),
        incident_before_metrics=_b1_before(),
    )
    assert res.decision == "worse"
    assert res.rollback_required is True


def test_post_stabilization_persistent_low_valid_rate_still_rolls_back() -> None:
    """안정화 구간(20초) 이후에도 유효 완료율 하한(0.70) 미달이 지속되면 정상적으로 worse 원복한다."""
    metrics = [
        _metric(0, offered=88, valid=40, rejections=48, p95_ms=2500.0),
        _metric(10, offered=88, valid=45, rejections=43, p95_ms=2500.0),
        _metric(20, offered=88, valid=50, rejections=38, p95_ms=2500.0),
        _metric(30, offered=88, valid=50, rejections=38, p95_ms=2500.0),
        _metric(40, offered=88, valid=50, rejections=38, p95_ms=2500.0),
    ]
    res = evaluate_r2_validation(
        metrics,
        enabled_at=_t(0),
        evaluated_at=_t(50),
        incident_before_metrics=_b1_before(),
    )
    assert res.decision == "worse"
    assert res.rollback_required is True


def test_deferred_incident_closes_after_5m_continuous_natural_recovery() -> None:
    """보류 사건(b1_deferred)이 5분(30개 10초 창) 연속 정상 관측 시
    조치 없이 자연 정상 복귀(natural_recovery_without_action)로 종료 판정된다."""
    healthy_5m = [_metric(i * 10, offered=60, valid=60, rejections=0, p95_ms=420.0) for i in range(30)]
    res = evaluate_deferred_incident_recovery(
        healthy_5m,
        since_at=_t(0),
        evaluated_at=_t(300),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before(),
    )
    assert res.decision == "improved"
    assert res.assessment_state == "normal_recovered"
    assert res.sustained_healthy_s == 300
    assert res.after_metrics["recovery_kind"] == "natural_recovery_without_action"
    assert res.after_metrics["close_reason"] == "natural_recovery_5m_without_action"


def test_deferred_incident_does_not_close_on_gap_or_fault_recurrence() -> None:
    """보류 사건 평가 중 관측 창 누락 또는 장애 재발 시 정상 시간을 잘못 누적하지 않고 보류를 유지한다."""
    # 150초 정상 -> 10초 장애 재발(p95=5000ms) -> 150초 정상 (연속 5분 미달)
    rows = [
        *[_metric(i * 10, offered=60, valid=60, rejections=0, p95_ms=420.0) for i in range(15)],
        _metric(150, offered=60, valid=50, rejections=0, p95_ms=5000.0),
        *[_metric((16 + i) * 10, offered=60, valid=60, rejections=0, p95_ms=420.0) for i in range(15)],
    ]
    res = evaluate_deferred_incident_recovery(
        rows,
        since_at=_t(0),
        evaluated_at=_t(310),
        detection_rule="a04_p95_gt_3000ms_for_30s",
        incident_before_metrics=_b1_before(),
    )
    assert res.decision == "pending"
    assert res.sustained_healthy_s == 150
