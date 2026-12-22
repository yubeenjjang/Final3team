"""STEP 5-7: R2 활성 중 신규 사건 중복 생성 방지 및 별개 장애 독립 감지 검증."""

from __future__ import annotations

from api.healing.metrics import detect


def _win(samples: list[float], *, rejections: int = 0, r2_shed_count: int = 0, timeouts: int = 0, upstream_samples: list[float] | None = None) -> dict:
    return {
        "samples": samples,
        "upstream_samples": upstream_samples if upstream_samples is not None else [50.0] * 10,
        "upstream_errors": 0,
        "rejections": rejections,
        "r2_shed_count": r2_shed_count,
        "timeouts": timeouts,
    }


def test_r2_intentional_shedding_does_not_fire_safety_incident() -> None:
    """R2 의도적 차단(rejections == r2_shed_count)만 있고 p95 <= 3000ms인 경우
    a04_rejections_or_timeouts_safety 신규 사건을 생성하지 않는다."""
    windows = [
        _win([2400.0] * 12, rejections=4, r2_shed_count=4, timeouts=0),
        _win([2500.0] * 12, rejections=5, r2_shed_count=5, timeouts=0),
        _win([2600.0] * 12, rejections=4, r2_shed_count=4, timeouts=0),
    ]
    state, detection = detect(windows, end=1_760_000_030, threshold=3000.0, state={})
    assert detection is None
    assert state["safety_active"] is False


def test_actual_timeout_still_fires_safety_incident_during_r2() -> None:
    """실제 처리 시간 초과(timeouts > 0)는 R2 의도적 차단과 무관하게 즉시 안전 신호를 발화한다."""
    windows = [
        _win([2400.0] * 12, rejections=4, r2_shed_count=4, timeouts=0),
        _win([2500.0] * 12, rejections=4, r2_shed_count=4, timeouts=1),
        _win([2600.0] * 12, rejections=4, r2_shed_count=4, timeouts=0),
    ]
    state, detection = detect(windows, end=1_760_000_030, threshold=3000.0, state={})
    assert detection is not None
    assert detection.threshold_exceeded_for_s == 0
    assert state["safety_active"] is True


def test_non_r2_general_rejection_still_fires_safety_incident() -> None:
    """R2 차단이 아닌 일반 HTTP 429/시스템 거절(rejections > r2_shed_count)은
    기존 안전 신호 감지를 유지한다."""
    windows = [
        _win([1200.0] * 12, rejections=5, r2_shed_count=3, timeouts=0),
        _win([1200.0] * 12, rejections=3, r2_shed_count=3, timeouts=0),
        _win([1200.0] * 12, rejections=3, r2_shed_count=3, timeouts=0),
    ]
    state, detection = detect(windows, end=1_760_000_030, threshold=3000.0, state={})
    assert detection is not None
    assert state["safety_active"] is True


def test_separate_upstream_degraded_fault_detected_independently() -> None:
    """상류 공급원 지연(upstream_status=degraded) 등 별개 장애는 정상 감지된다."""
    windows = [
        _win([4200.0] * 12, rejections=0, r2_shed_count=0, timeouts=0, upstream_samples=[2500.0] * 10),
        _win([4300.0] * 12, rejections=0, r2_shed_count=0, timeouts=0, upstream_samples=[2600.0] * 10),
        _win([4400.0] * 12, rejections=0, r2_shed_count=0, timeouts=0, upstream_samples=[2700.0] * 10),
    ]
    state = {"end": 1_760_000_020, "since": 1_759_999_990, "active": False, "safety_active": False}
    next_state, detection = detect(windows, end=1_760_000_030, threshold=3000.0, state=state)
    assert detection is not None
    assert detection.upstream_status == "degraded"
    assert next_state["active"] is True
