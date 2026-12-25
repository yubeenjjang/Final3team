"""W48 복구 정책(w48-v1) — R2(bounded_queue_adjust) 허용·차단 및 한도 검사."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import math
import os
import re
from typing import Any

from api.schemas.healing import ActionLimits, ActiveAction, AllowedAction, AllowedActions, RejectedAction

POLICY_VERSION = "w48-v1"
DEFAULT_DETECTION_P95_MS = 3000.0
DEFAULT_MIN_SAMPLES = 30
DEFAULT_SUSTAIN_SECONDS = 30
DEFAULT_MAX_MINUTES = 6  # [D1] 정상 복귀 기준 300초(10초 창 30개) + 10초 창 정렬·수집 여유 → 최대 활성 360초(안전 TTL 420초)
DEFAULT_MAX_ACTIVE_ACTIONS = 1
DEFAULT_MAX_ATTEMPTS_PER_INCIDENT = 3
# API 설계서 §8-4 ⑤ 기준표: ROUTE_WORKER_CONCURRENCY=20, ROUTE_QUEUE_MAX=50(조정 범위 20~100).
# R2 보호 조치는 무제한 병렬 실행을 제어된 동시성·대기열로 제한한다.
DEFAULT_R2_MAX_CONCURRENCY = 4
MIN_R2_MAX_CONCURRENCY = 1
MAX_R2_MAX_CONCURRENCY = 20
DEFAULT_R2_QUEUE_MAX = 50
MIN_R2_QUEUE_MAX = 20
MAX_R2_QUEUE_MAX = 100
ROLLBACK_CONDITION = "거절이나 시간 초과가 늘거나 유효 완료율이 떨어짐"

_RULE_P95_RE = re.compile(
    r"(?:a04_p95_gt_|p95_ms\s*>\s*)(?P<ms>[0-9]+(?:\.[0-9]+)?)\s*(?:ms)?",
    re.IGNORECASE,
)


def _clamp_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


def parse_detection_threshold_ms(detection_rule: object, default: float = DEFAULT_DETECTION_P95_MS) -> float:
    if isinstance(detection_rule, str):
        match = _RULE_P95_RE.search(detection_rule)
        if match:
            value = float(match.group("ms"))
            if math.isfinite(value) and value > 0:
                return value
    return default


class W48RecoveryPolicy:
    """실서비스(live) 및 부하 주입(injected_test) 사건 공용 W48 정책 평가기.

    - STEP 1(12/18 최소 통합 목표)은 R2(`bounded_queue_adjust`) 완주를 우선하며,
      R6(`safe_degrade`) 런타임 전환은 후순위로 보류한다.
    - `api.services.healing.RecoveryPolicy` 프로토콜 및 `agents.healing_contract.normalize_a18_policy`,
      `agents.a19_plan.build_a19_select_payload` 계약을 만족한다.
    """

    def __init__(
        self,
        *,
        policy_version: str = POLICY_VERSION,
        default_threshold_ms: float = DEFAULT_DETECTION_P95_MS,
        min_samples: int = DEFAULT_MIN_SAMPLES,
        sustain_seconds: int = DEFAULT_SUSTAIN_SECONDS,
        max_minutes: int = DEFAULT_MAX_MINUTES,
        max_concurrency: int | None = None,
        queue_max: int | None = None,
        max_active_actions: int = DEFAULT_MAX_ACTIVE_ACTIONS,
        max_attempts_per_incident: int = DEFAULT_MAX_ATTEMPTS_PER_INCIDENT,
    ) -> None:
        if not policy_version or not policy_version.strip():
            raise ValueError("policy_version은 비어 있을 수 없습니다.")
        if not math.isfinite(default_threshold_ms) or default_threshold_ms <= 0:
            raise ValueError("default_threshold_ms는 양수여야 합니다.")
        if min_samples < 1 or sustain_seconds < 1 or max_minutes < 1:
            raise ValueError("표본·지속 시간·조치 시간 한도는 1 이상이어야 합니다.")
        if max_active_actions < 1 or max_attempts_per_incident < 1:
            raise ValueError("동시 조치·시도 한도는 1 이상이어야 합니다.")

        resolved_concurrency = (
            max_concurrency
            if max_concurrency is not None
            else _clamp_int_env(
                "HEALING_R2_MAX_CONCURRENCY",
                DEFAULT_R2_MAX_CONCURRENCY,
                MIN_R2_MAX_CONCURRENCY,
                MAX_R2_MAX_CONCURRENCY,
            )
        )
        resolved_queue_max = (
            queue_max
            if queue_max is not None
            else _clamp_int_env(
                "ROUTE_QUEUE_MAX",
                DEFAULT_R2_QUEUE_MAX,
                MIN_R2_QUEUE_MAX,
                MAX_R2_QUEUE_MAX,
            )
        )
        if not MIN_R2_MAX_CONCURRENCY <= resolved_concurrency <= MAX_R2_MAX_CONCURRENCY:
            raise ValueError(
                f"max_concurrency는 {MIN_R2_MAX_CONCURRENCY}~{MAX_R2_MAX_CONCURRENCY} 범위여야 합니다."
            )
        if not MIN_R2_QUEUE_MAX <= resolved_queue_max <= MAX_R2_QUEUE_MAX:
            raise ValueError(
                f"queue_max는 {MIN_R2_QUEUE_MAX}~{MAX_R2_QUEUE_MAX} 범위여야 합니다."
            )

        self.policy_version = policy_version.strip()
        self.default_threshold_ms = float(default_threshold_ms)
        self.min_samples = int(min_samples)
        self.sustain_seconds = int(sustain_seconds)
        self.max_minutes = int(max_minutes)
        self.max_concurrency = int(resolved_concurrency)
        self.queue_max = int(resolved_queue_max)
        self.max_active_actions = int(max_active_actions)
        self.max_attempts_per_incident = int(max_attempts_per_incident)

    def _r2_denial_reason(
        self,
        incident: Mapping[str, Any],
        simulation: Mapping[str, Any] | None,
    ) -> str | None:
        failure_domain = incident.get("failure_domain")
        if failure_domain != "internal_route":
            return f"내부 귀가 과부하 사건이 아님(failure_domain={failure_domain})"

        before_metrics = incident.get("before_metrics")
        detection = before_metrics.get("detection") if isinstance(before_metrics, Mapping) else None
        if not isinstance(detection, Mapping) or not detection:
            return "감지 관측 근거(detection)가 없음"

        sample_status = detection.get("sample_status")
        sample_count = detection.get("sample_count")
        if (
            sample_status != "valid"
            or type(sample_count) is not int
            or sample_count < self.min_samples
        ):
            return f"유효 완료 표본 {self.min_samples}개 이상 조건 미충족"

        sustained = detection.get("threshold_exceeded_for_s")
        if type(sustained) is not int or sustained < self.sustain_seconds:
            return f"지연 임계값 초과 {self.sustain_seconds}초 지속 조건 미충족"

        threshold_ms = parse_detection_threshold_ms(
            incident.get("detection_rule"),
            default=self.default_threshold_ms,
        )
        p95_ms = detection.get("p95_ms")
        if (
            type(p95_ms) not in (int, float)
            or not math.isfinite(p95_ms)
            or float(p95_ms) <= threshold_ms
        ):
            return f"30초 완료 지연 p95가 임계값({threshold_ms:g}ms)을 초과하지 않음"

        upstream_status = detection.get("upstream_status")
        if upstream_status != "normal":
            if upstream_status == "degraded":
                return "외부 길찾기 공급원 지연·오류가 관측되어 내부 대기열 조정 금지"
            return "외부 길찾기 공급원 정상 근거 미확보(upstream_status=unknown)"

        if incident.get("injected_test"):
            if simulation is None:
                return "모의 장애 사건의 부하 시험 정보(simulation)를 확인할 수 없음"
            if simulation.get("scenario") == "duplicate_keys":
                return "동일 경로 키 반복 부하(A-1) 시나리오는 R2 적용 대상이 아님"

        metrics_before = before_metrics.get("metrics_before") if isinstance(before_metrics, Mapping) else None
        if isinstance(metrics_before, Mapping):
            dup_ratio = metrics_before.get("duplicate_ratio")
            if (
                type(dup_ratio) in (int, float)
                and math.isfinite(dup_ratio)
                and float(dup_ratio) >= 0.5
            ):
                return "중복 요청 비율(0.5 이상)이 높은 중복 부하 사건은 R2 적용 대상이 아님"

        return None

    def evaluate(
        self,
        incident: Mapping[str, Any],
        simulation: Mapping[str, Any] | None,
        *,
        active: list[ActiveAction],
        attempts_used: int,
        evaluated_at: datetime,
    ) -> AllowedActions:
        r2_denial = self._r2_denial_reason(incident, simulation)
        r2_allowed = r2_denial is None

        allowed: list[AllowedAction] = []
        denied: dict[str, str] = {
            "singleflight_enable": "기본 _flights 외 독립 복구 토글 미제공",
            "safe_degrade": (
                "현재 유효 경로 제공을 유지할 수 있음(R2 우선 적용)"
                if r2_allowed
                else "STEP 1 범위에서 R6 자동 전환 보류(운영자 확인)"
            ),
            "valid_cache_serve": "기본 메모리 캐시 외 독립 복구 토글 미제공",
            "fallback_provider_switch": (
                "외부 공급원 장애 사건이 아님"
                if incident.get("failure_domain") == "internal_route"
                else "2차 공급원 실호출·일일 한도 검증 게이트 미연결"
            ),
            "rollback": "활성 조치의 원복은 실행기가 처리함" if active else "켜진 조치 없음",
        }

        if r2_allowed:
            allowed.append(
                AllowedAction(
                    action="bounded_queue_adjust",
                    preconditions={"upstream_p95_normal": True},
                    limits={
                        "max_minutes": self.max_minutes,
                        "max_concurrency": self.max_concurrency,
                        "queue_max": self.queue_max,
                    },
                    rollback_if=ROLLBACK_CONDITION,
                )
            )
        else:
            denied["bounded_queue_adjust"] = r2_denial or "내부 과부하·공급원 정상 조건 미충족"

        # The local admin trial used these isolated supplier actions before the
        # HTTP service switched from MockA2Policy to W48RecoveryPolicy.
        baseline = incident.get("before_metrics")
        baseline = baseline.get("metrics_baseline") if isinstance(baseline, Mapping) else None
        detection = incident.get("before_metrics")
        detection = detection.get("detection") if isinstance(detection, Mapping) else None
        demo = baseline.get("festival_demo") if isinstance(baseline, Mapping) else None
        failures = detection.get("failures") if isinstance(detection, Mapping) else None
        trial_enabled = (
            os.getenv("APP_ENV") == "local"
            and os.getenv("HEALING_LAB_ENABLED") == "true"
            and os.getenv("ROUTE_PROVIDER") == "mock"
            and os.getenv("DB_HOST") == "db"
        )
        if (trial_enabled and incident.get("injected_test") is True
                and simulation is not None and simulation.get("code_version") == "festival-provider-demo"
                and demo in {"DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2"}
                and incident.get("failure_domain") == (
                    "route_upstream" if demo in {"DEMO_B1", "DEMO_C1"} else "crowd_upstream")
                and isinstance(failures, Mapping)
                and sum(value for value in failures.values() if type(value) is int and value > 0) >= 2
                and (demo.startswith("DEMO_B") or (
                    type(detection.get("route_p95_ms")) in (int, float)
                    and detection["route_p95_ms"] > 3000
                    and type(detection.get("route_threshold_seconds")) is int
                    and detection["route_threshold_seconds"] >= 30))):
            action = "fallback_provider_switch" if demo in {"DEMO_B1", "DEMO_C1"} else "safe_degrade"
            denied.pop(action, None)
            allowed.append(AllowedAction(
                action=action, preconditions={"isolated_trial": True},
                limits={"max_minutes": 5}, rollback_if=ROLLBACK_CONDITION,
            ))

        # Isolated AWS F-1 (DEMO_F1) DB latency trial: block all global recovery
        # actions and allow ONLY trial-scoped valid_cache_serve.
        from api.healing.f1_trial_runtime import (
            F1_TRIAL_ACTION,
            f1_trial_enabled,
            is_f1_trial_incident,
        )

        if f1_trial_enabled() and is_f1_trial_incident(incident, simulation):
            allowed = [
                AllowedAction(
                    action=F1_TRIAL_ACTION,
                    preconditions={"isolated_f1_trial": True},
                    limits={"max_minutes": 3},
                    rollback_if=ROLLBACK_CONDITION,
                )
            ]
            denied = {
                "bounded_queue_adjust": "F-1 격리 시험에서는 전역 복구 조치(R2)를 차단합니다",
                "singleflight_enable": "F-1 격리 시험에서는 전역 복구 조치를 차단합니다",
                "safe_degrade": "F-1 격리 시험에서는 전역 복구 조치를 차단합니다",
                "fallback_provider_switch": "F-1 격리 시험에서는 전역 복구 조치를 차단합니다",
                "rollback": "활성 조치의 원복은 실행기가 처리함" if active else "켜진 조치 없음",
            }

        bounded_used = max(0, min(int(attempts_used), self.max_attempts_per_incident))
        return AllowedActions(
            incident_id=str(incident["incident_id"]),
            failure_domain=str(incident["failure_domain"]),
            policy_version=self.policy_version,
            evaluated_at=evaluated_at,
            active_actions=list(active),
            allowed=allowed,
            not_allowed=[
                RejectedAction(action=action, reason=reason)
                for action, reason in denied.items()
            ],
            limits=ActionLimits(
                max_active_actions=self.max_active_actions,
                max_attempts_per_incident=self.max_attempts_per_incident,
                attempts_used=bounded_used,
            ),
        )
