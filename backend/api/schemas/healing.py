"""A15/A16/A18/A19 HTTP 계약과 내부 관측 입력."""

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

INCIDENT_PATTERN = r"^inc_[0-9A-Za-z]{6,26}$"
SIMULATION_PATTERN = r"^sim_[0-9A-Za-z]{6,26}$"
IncidentId = Annotated[str, StringConstraints(pattern=INCIDENT_PATTERN)]
SimulationId = Annotated[str, StringConstraints(pattern=SIMULATION_PATTERN)]
Phase = Literal["live", "baseline", "fault", "after_action"]
FailureDomain = Literal["internal_route", "route_upstream", "agent", "crowd_upstream", "ingestion"]
IncidentStatus = Literal["open", "diagnosing", "recovering", "validating", "closed"]
Window = Literal["10s", "1m", "5m", "15m"]
Action = Literal[
    "singleflight_enable", "bounded_queue_adjust", "valid_cache_serve",
    "fallback_provider_switch", "safe_degrade", "rollback", "bounded_retry", "circuit_breaker",
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00]+$")]
Count = Annotated[int, Field(ge=0)]
Duration = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Ratio = Annotated[float, Field(ge=0, le=1)]
Observation = dict[str, Any]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class DetectionInput(InputModel):
    from_at: AwareDatetime = Field(alias="from")
    to_at: AwareDatetime = Field(alias="to")
    sample_count: Count
    p95_ms: Duration | None
    threshold_exceeded_for_s: Count
    sample_status: Literal["valid", "insufficient_sample"]
    upstream_status: Literal["normal", "degraded", "unknown"]

    @model_validator(mode="after")
    def check_window(self):
        if self.to_at - self.from_at != timedelta(seconds=30):
            raise ValueError("감지 관측창은 30초입니다.")
        if self.sample_status == "valid" and (self.sample_count < 30 or self.p95_ms is None):
            raise ValueError("유효 판정에는 완료 표본 30개와 원시 p95가 필요합니다.")
        return self


class CrowdDetectionInput(InputModel):
    from_at: AwareDatetime = Field(alias="from")
    to_at: AwareDatetime = Field(alias="to")
    sample_count: Count
    p95_ms: Duration | None
    failures: dict[Literal["connect", "server_error", "timeout", "rate_limited", "stale", "unavailable"], Count]
    route_p95_ms: Duration | None = None
    route_threshold_seconds: Count | None = None

    @model_validator(mode="after")
    def check_observation(self):
        if self.to_at - self.from_at != timedelta(seconds=30):
            raise ValueError("혼잡도 장애 관측창은 30초입니다.")
        if (self.route_p95_ms is None) != (self.route_threshold_seconds is None):
            raise ValueError("복합 장애의 귀가 지표와 경과 시간이 함께 필요합니다.")
        if not 0 < sum(self.failures.values()) <= self.sample_count:
            raise ValueError("실패 건수와 관측 표본 수를 확인해 주세요.")
        return self


class RouteMetricInput(InputModel):
    phase: Phase
    window_at: AwareDatetime
    offered_requests: Count
    accepted_count: Count
    valid_completed_count: Count
    rejections: Count
    timeouts: Count
    errors: Count
    unique_route_keys: Count
    backend_execution_count: Count
    shared_request_count: Count
    cache_hits: Count
    duplicate_ratio: Ratio | None = None
    queue_depth_max: Count | None = None
    inflight_max: Count | None = None
    p50_ms: Duration | None = None
    p95_ms: Duration | None = None
    internal_p95_ms: Duration | None = None
    upstream_p95_ms: Duration | None = None
    is_mock: bool

    @model_validator(mode="after")
    def check_counts(self):
        if self.window_at.timestamp() % 10:
            raise ValueError("지표 창은 10초 경계에서 시작해야 합니다.")
        if max(self.accepted_count, self.valid_completed_count, self.rejections,
               self.timeouts, self.errors, self.unique_route_keys) > self.offered_requests:
            raise ValueError("지표 건수가 전체 요청 수를 넘습니다.")
        return self


class MetricsQuery(InputModel):
    scope: Literal["route", "site", "host"] = "route"
    incident_id: IncidentId | None = None
    simulation_id: SimulationId | None = None
    phase: Phase | None = None
    window: Window = "5m"
    from_at: AwareDatetime | None = Field(default=None, alias="from")
    to_at: AwareDatetime | None = Field(default=None, alias="to")


class IncidentQuery(InputModel):
    failure_domain: FailureDomain | None = None
    status: IncidentStatus | None = None
    active_only: bool = False
    from_at: AwareDatetime | None = Field(default=None, alias="from")
    to_at: AwareDatetime | None = Field(default=None, alias="to")
    simulation_id: SimulationId | None = None
    test_mode: bool | None = None
    sort: Literal["detected_at", "-detected_at"] = "-detected_at"
    page: int = Field(default=1, ge=1, le=2**31 - 1)
    page_size: int = Field(default=20, ge=1, le=100)


class IncidentItem(BaseModel):
    recovery_started_at: datetime | None = None
    incident_id: str
    failure_domain: FailureDomain
    status: IncidentStatus
    detection_rule: str
    detected_at: datetime
    closed_at: datetime | None
    simulation_id: str | None
    comparison_arm: str | None
    test_mode: bool
    final_mode: str | None
    mttr_s: int | None


class IncidentPage(BaseModel):
    items: list[IncidentItem]
    total: int
    page: int
    page_size: int


class MetricSummary(BaseModel):
    offered_requests: int | None = None
    valid_completed_count: int | None = None
    valid_route_rate: float | None = None
    p95_ms: float | None = None


class MetricsFilter(BaseModel):
    incident_id: str | None
    simulation_id: str | None
    phase: Phase | None


class MetricPoint(MetricSummary):
    mean_ms: float | None = None
    db_p95_ms: float | None = None
    metric_id: str | None = None
    window_at: datetime
    simulation_id: str | None
    phase: Phase
    accepted_count: int
    rejections: int
    timeouts: int
    errors: int
    error_rate: float | None
    unique_route_keys: int | None
    duplicate_ratio: float | None
    backend_execution_count: int
    shared_request_count: int
    cache_hits: int
    queue_depth_max: int | None
    inflight_max: int | None
    p50_ms: float | None
    internal_p95_ms: float | None
    upstream_p95_ms: float | None
    is_mock: bool


class MetricsResult(BaseModel):
    detection_p95_ms: float | None = None
    window: Window
    from_at: datetime = Field(serialization_alias="from")
    to_at: datetime = Field(serialization_alias="to")
    filter: MetricsFilter
    summary: MetricSummary
    series: list[MetricPoint]
    evidence_refs: list[str]
    p95_aggregation: Literal["max_of_windows"] | None = None


class StopCondition(InputModel):
    max_minutes: Annotated[int, Field(strict=True, gt=0)]
    rollback_if: Reason


class RejectedAction(InputModel):
    action: Action
    reason: Reason


class RecoveryPlanInput(InputModel):
    decision: Literal["select", "defer", "reject"]
    action: Action | None = None
    reasons: Annotated[list[Reason], Field(min_length=1)]
    rejected_actions: list[RejectedAction] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    stop_condition: StopCondition | None = None

    @model_validator(mode="after")
    def check_actions(self):
        if self.decision == "select" and self.action is None:
            raise ValueError("select 결정에는 조치가 필요합니다.")
        actions = {item.action for item in self.rejected_actions}
        if len(actions) != len(self.rejected_actions) or self.action in actions:
            raise ValueError("기각한 조치가 중복되었거나 선택한 조치를 포함합니다.")
        return self


class PlanReceipt(BaseModel):
    plan_id: str
    incident_id: str
    decided_by: Literal["rule_policy", "recovery_agent"]
    policy_verdict: Literal["allowed", "denied"]
    execution: Literal["scheduled_by_policy_gate", "not_scheduled"]
    attempt_id: str | None


class ActiveAction(BaseModel):
    action: Action
    attempt_id: str
    enabled_at: datetime
    expires_at: datetime | None


class AllowedAction(BaseModel):
    action: Action
    preconditions: dict[str, bool]
    limits: dict[str, int]
    rollback_if: str


class ActionLimits(BaseModel):
    max_active_actions: int
    max_attempts_per_incident: int
    attempts_used: int


class AllowedActions(BaseModel):
    incident_id: str
    failure_domain: str
    policy_version: str
    evaluated_at: datetime
    active_actions: list[ActiveAction]
    allowed: list[AllowedAction]
    not_allowed: list[RejectedAction]
    limits: ActionLimits


class RouteRecoveryWindow(BaseModel):
    window_at: datetime
    p95_ms: float | None
    valid_route_rate: float | None
    offered_requests: int
    valid_completed_count: int
    has_latency_samples: bool


class RouteRecoveryComparison(BaseModel):
    window_seconds: Literal[10] = 10
    before: list[RouteRecoveryWindow]
    after: list[RouteRecoveryWindow]
    # This is a short post-action verification, not sustained recovery.
    after_observation_limited: bool = True


class IncidentDetail(BaseModel):
    incident_id: str
    failure_domain: str
    status: str
    detected_at: datetime
    closed_at: datetime | None
    simulation_id: str | None
    comparison_arm: str | None
    responder_type: str | None
    test_mode: bool
    offered_load: Observation | None
    detection_rule: str
    detection: Observation | None
    metrics_baseline: Observation | None
    metrics_before: Observation
    metrics_after: Observation | None
    route_recovery_comparison: RouteRecoveryComparison | None = None
    diagnosis: Observation | None
    recovery_plans: list[Observation]
    recovery_attempts: list[Observation]
    status_history: list[Observation]
    final_mode: str | None
    agent_runs: list[Observation]
