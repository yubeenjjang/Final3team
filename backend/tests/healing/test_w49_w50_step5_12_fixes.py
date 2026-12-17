"""STEP 5-12: 경계값(14/20 vs 13/20), R2 차단 0건 대조, 복구 귀속 분리 검증."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from api.healing.validation import evaluate_r2_validation
from api.schemas.healing import RouteMetricInput


def _t(offset_s: int) -> datetime:
    return datetime(2026, 12, 17, 15, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)


def _win(offset_s: int, *, offered: int = 20, valid: int = 14, rejections: int = 6, p95_ms: float = 1400.0) -> RouteMetricInput:
    return RouteMetricInput(
        phase="live",
        window_at=_t(offset_s),
        offered_requests=offered,
        accepted_count=max(0, offered - rejections),
        valid_completed_count=valid,
        rejections=rejections,
        timeouts=0,
        errors=0,
        unique_route_keys=valid,
        backend_execution_count=valid,
        shared_request_count=0,
        cache_hits=0,
        p50_ms=700.0,
        p95_ms=p95_ms,
        internal_p95_ms=p95_ms,
        upstream_p95_ms=50.0,
        is_mock=False,
    )


def _before() -> dict:
    return {
        "detection": {"p95_ms": 4400.0, "sample_count": 60, "sample_status": "valid", "upstream_status": "normal"},
        "metrics_baseline": {"p95_ms": 1400.0, "valid_route_rate": 0.95, "rejections": 0, "timeouts": 0},
        "metrics_before": {"p95_ms": 4400.0, "valid_route_rate": 0.95, "rejections": 0, "timeouts": 0},
    }


def test_boundary_14_of_20_vs_13_of_20_and_zero_r2_shed_control() -> None:
    """경계값 14/20(0.70)은 하한 미만이 아니므로 pending, 13/20(0.65 < 0.70)은 worse,
    R2 의도적 차단 0건(일반 429)으로 명시된 14/20은 즉시 worse."""
    at_boundary = [_win(i * 10, offered=20, valid=14, rejections=6) for i in range(5)]
    res_boundary = evaluate_r2_validation(
        at_boundary, enabled_at=_t(0), evaluated_at=_t(50), incident_before_metrics=_before(),
    )
    assert res_boundary.decision == "pending"
    assert res_boundary.assessment_state == "protection_effective"

    below_boundary = [_win(i * 10, offered=20, valid=13, rejections=7) for i in range(5)]
    res_below = evaluate_r2_validation(
        below_boundary, enabled_at=_t(0), evaluated_at=_t(50), incident_before_metrics=_before(),
    )
    assert res_below.decision == "worse"
    assert res_below.rollback_required is True

    # R2 의도적 차단 0건(일반 시스템 거절 6/20 = 30%) -> 경계값 14/20이어도 즉시 worse
    zero_r2_shed = {int(_t(i * 10).timestamp()): 0 for i in range(5)}
    res_non_r2 = evaluate_r2_validation(
        at_boundary, enabled_at=_t(0), evaluated_at=_t(50), incident_before_metrics=_before(),
        r2_shed_by_window=zero_r2_shed,
    )
    assert res_non_r2.decision == "worse"
    assert res_non_r2.rollback_required is True


def test_recovery_attribution_distinguishes_action_assisted_from_post_fault_r2() -> None:
    """R2가 실제 차단/부하 완화에 개입한 경우(action_assisted_recovery)와
    장애 종료 후 뒤늦게 R2가 적용되어 차단 0건·초기부터 정상 p95인 경우(unclear_causality_post_fault_r2)를 구분한다."""
    # 1) 초기 R2 차단 후 5분 정상 복귀 -> action_assisted_recovery
    assisted = [
        *[_win(i * 10, offered=20, valid=16, rejections=4, p95_ms=2200.0) for i in range(3)],
        *[_win((3 + i) * 10, offered=20, valid=20, rejections=0, p95_ms=450.0) for i in range(30)],
    ]
    res_assisted = evaluate_r2_validation(
        assisted, enabled_at=_t(0), evaluated_at=_t(330), incident_before_metrics=_before(),
    )
    assert res_assisted.decision == "improved"
    assert res_assisted.after_metrics["recovery_kind"] == "action_assisted_recovery"

    # 2) 장애 종료 후 R2 적용(처음부터 차단 0건, p95 정상) -> unclear_causality_post_fault_r2
    post_fault = [_win(i * 10, offered=20, valid=20, rejections=0, p95_ms=450.0) for i in range(30)]
    res_post = evaluate_r2_validation(
        post_fault, enabled_at=_t(0), evaluated_at=_t(300), incident_before_metrics=_before(),
    )
    assert res_post.decision == "improved"
    assert res_post.after_metrics["recovery_kind"] == "unclear_causality_post_fault_r2"
