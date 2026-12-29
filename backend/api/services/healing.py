"""사건 기록과 A19 정책 게이트. 감지·설정 변경·재검증 판정은 호출자가 수행합니다."""

import hashlib
import json
import os
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session
from ulid import ULID

from api.errors import ApiError
from api.healing.policy import POLICY_VERSION, W48RecoveryPolicy
from api.repositories import healing as store
from api.schemas.healing import (
    ActiveAction, AllowedAction, AllowedActions, CrowdDetectionInput, DetectionInput, IncidentDetail, IncidentPage, IncidentQuery, MetricPoint,
    MetricsQuery, MetricsResult, RecoveryPlanInput, RouteMetricInput, RouteRecoveryComparison,
    RouteRecoveryWindow, StopCondition, Window,
)

_WINDOW_SECONDS = {"10s": 10, "1m": 60, "5m": 300, "15m": 900}
_METRIC_WINDOW = timedelta(seconds=_WINDOW_SECONDS["10s"])
_IMPACT_COUNTS = (
    "offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors",
)
_COUNTS = (*_IMPACT_COUNTS, "backend_execution_count", "shared_request_count", "cache_hits")
_MAXIMA = ("queue_depth_max", "inflight_max", "p95_ms", "internal_p95_ms", "upstream_p95_ms")
_ROLLBACK = "거절이나 시간 초과가 늘거나 유효 완료율이 떨어짐"
_AGENT_RUN_ID = re.compile(r"ar_[0-9A-Za-z]{6,26}")
_DEFAULT_CLAIM_LEASE = timedelta(seconds=300)
_PENDING_RESERVATION_STATUSES = ("reserved", "claimed")


def now() -> datetime:
    return datetime.now(timezone.utc)


def _id(prefix: str) -> str:
    return f"{prefix}_{ULID()}"


def _metric_id(row: dict) -> str:
    return f"rqm_{row['metric_id']}"


def _require_incident(db: Session, incident_id: str, *, lock: bool = False) -> dict:
    return _incident_or_404(store.incident(db, incident_id, lock=lock))


def _incident_or_404(incident: dict | None) -> dict:
    if incident is None:
        raise ApiError(404, "INCIDENT_NOT_FOUND", "사건을 찾을 수 없어요.")
    return incident


def _require_open(incident: dict) -> None:
    if incident["status"] == "closed":
        raise ApiError(409, "INCIDENT_CLOSED", "이미 종료된 사건이에요.")


def _event(db: Session, incident: dict, status: str, at: datetime, note: str,
           ref: str | None = None, *, actor: str = "service") -> None:
    if incident["status"] != status:
        store.set_status(db, incident["incident_id"], status, at)
    store.append_event(db, incident["incident_id"], incident["status"], status, at, actor, ref, note)
    incident["status"] = status


def _detection_period(detection: dict) -> tuple[datetime | None, datetime | None]:
    start, end = detection.get("from"), detection.get("to")
    return (datetime.fromisoformat(start), datetime.fromisoformat(end)) if start and end else (None, None)


def _max(rows: Sequence[dict], key: str):
    return max((row[key] for row in rows if row[key] is not None), default=None)


def _ratio(count: int, offered: int) -> float | None:
    return count / offered if offered else None


def _summary(rows: Sequence[dict]) -> dict:
    if not rows:
        return {}
    offered = sum(row["offered_requests"] for row in rows)
    completed = sum(row["valid_completed_count"] for row in rows)
    return dict(offered_requests=offered, valid_completed_count=completed,
                valid_route_rate=_ratio(completed, offered), p95_ms=_max(rows, "p95_ms"))


def _series(rows: Sequence[dict], window: Window) -> list[MetricPoint]:
    seconds = _WINDOW_SECONDS[window]
    buckets = defaultdict(list)
    for row in rows:
        start = row["window_at"] if window == "10s" else datetime.fromtimestamp(
            row["window_at"].timestamp() // seconds * seconds, timezone.utc)
        buckets[start, row["simulation_id"], row["phase"], row["is_mock"]].append(row)

    series = []
    for (start, simulation_id, phase, is_mock), bucket in sorted(
        buckets.items(), key=lambda item: (item[0][0], item[0][1] or "", *item[0][2:])
    ):
        counts = {name: sum(row[name] for row in bucket) for name in _COUNTS}
        single = bucket[0] if len(bucket) == 1 else {}
        series.append(MetricPoint(
            window_at=start, simulation_id=simulation_id, phase=phase, is_mock=is_mock,
            metric_id=_metric_id(bucket[0]) if window == "10s" else None,
            **counts, **{key: _max(bucket, key) for key in _MAXIMA},
            **{key: single.get(key) for key in ("unique_route_keys", "duplicate_ratio", "p50_ms")},
            valid_route_rate=_ratio(counts["valid_completed_count"], counts["offered_requests"]),
            error_rate=_ratio(counts["rejections"] + counts["timeouts"] + counts["errors"],
                              counts["offered_requests"]),
        ))
    return series


def record_route_metric(metric: RouteMetricInput, *, simulation_id: str | None = None,
                        test_mode: bool = False) -> str:
    """완료된 10초 지표를 미연결 상태로 저장합니다. 같은 값의 재시도에는 같은 ID를 반환합니다."""
    start = metric.window_at.astimezone(timezone.utc)
    if start.second % _WINDOW_SECONDS["10s"] or start.microsecond:
        raise ValueError("지표 창은 10초 경계에서 시작해야 합니다.")
    if start > now() - _METRIC_WINDOW:
        raise ValueError("완료된 10초 지표만 저장할 수 있어요.")
    phase_matches = metric.phase != "live" if test_mode else metric.phase == "live"
    if metric.is_mock != test_mode or not phase_matches:
        raise ValueError("지표의 phase와 시험 분류를 확인해 주세요.")
    with store.transaction() as db:
        if simulation_id is not None and store.simulation(db, simulation_id) is None:
            raise ApiError(404, "SIMULATION_NOT_FOUND", "부하 시험을 찾을 수 없어요.")
        return f"rqm_{store.save_metric(db, metric, simulation_id)}"


def purge_unlinked_route_metrics(older_than: timedelta) -> int:
    """보관 기간이 지난 미연결 live 지표를 지우고 삭제 건수를 반환합니다."""
    if older_than <= timedelta(0):
        raise ValueError("지표 보관 기간은 0보다 길어야 합니다.")
    with store.transaction() as db:
        return store.purge_unlinked_live_metrics(db, now() - older_than)


def _stored_detection_metrics(db: Session, refs: Sequence[str], *, at: datetime,
                              simulation_id: str | None, test_mode: bool) -> list[dict]:
    ids = []
    for ref in refs:
        if not isinstance(ref, str) or not re.fullmatch(r"rqm_[1-9][0-9]{0,18}", ref) or int(ref[4:]) > 2**63 - 1:
            raise ValueError("저장된 지표의 rqm_ ID를 확인해 주세요.")
        ids.append(int(ref[4:]))
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("서로 다른 저장 지표 ID를 한 개 이상 전달해 주세요.")
    rows = store.lock_metrics(db, ids)
    if len(rows) != len(ids):
        raise ValueError("저장된 지표를 찾을 수 없어요.")
    if any(row["incident_id"] is not None for row in rows):
        raise ValueError("이미 다른 사건에 연결된 지표가 있어요.")
    phases = {"baseline", "fault"} if test_mode else {"live"}
    if any(row["simulation_id"] != simulation_id or row["is_mock"] != test_mode
           or row["phase"] not in phases or row["window_at"] + _METRIC_WINDOW > at for row in rows):
        raise ValueError("지표의 시험 ID·분류·완료 시각을 확인해 주세요.")
    return rows


def record_detection(
    *, detection: DetectionInput | CrowdDetectionInput, detection_rule: str,
    metrics: Sequence[RouteMetricInput] | None = None, metric_ids: Sequence[str] | None = None,
    failure_domain: Literal["internal_route", "route_upstream", "crowd_upstream"] = "internal_route",
    detected_at: datetime | None = None, simulation_id: str | None = None, test_mode: bool = False,
    metrics_before: dict | None = None, metrics_baseline: dict | None = None,
) -> str:
    """원시 30초 감지값과 10초 지표를 사건에 연결하고 inc_ ID를 반환합니다.

    실서비스는 metric_ids로 이미 저장된 행을 전달합니다. 모의 시험은 metrics로
    원본 행을 전달할 수도 있습니다. 관측창에 포함된 fault/live 행을 감지 근거로 저장합니다.
    """
    at = detected_at or now()
    demo_upstream = test_mode and failure_domain == "route_upstream" and (
        (metrics_baseline or {}).get("festival_demo") in {"DEMO_B1", "DEMO_C1"}
    )
    if isinstance(detection, CrowdDetectionInput) != (failure_domain == "crowd_upstream" or demo_upstream):
        raise ValueError("감지 도메인과 관측 유형이 일치해야 합니다.")
    if (metrics is None) == (metric_ids is None):
        raise ValueError("metrics 또는 metric_ids 중 하나를 전달해 주세요.")
    if metrics is not None and not test_mode:
        raise ValueError("실서비스 감지에는 저장된 지표의 metric_ids를 전달해 주세요.")
    if at < detection.to_at or (metrics is not None and any(
        item.window_at + _METRIC_WINDOW > at or not item.is_mock or item.phase not in {"baseline", "fault"}
        for item in metrics
    )):
        raise ValueError("감지 시각·지표 완료 시각·시험 분류를 확인해 주세요.")
    incident_id = _id("inc")
    with store.transaction() as db:
        if simulation_id is not None and store.simulation(db, simulation_id) is None:
            raise ApiError(404, "SIMULATION_NOT_FOUND", "부하 시험을 찾을 수 없어요.")
        if metric_ids is not None:
            rows = _stored_detection_metrics(db, metric_ids, at=at, simulation_id=simulation_id, test_mode=test_mode)
        else:
            rows = [dict(metric_id=store.add_metric(db, metric, simulation_id),
                         phase=metric.phase, window_at=metric.window_at)
                    for metric in sorted(metrics, key=lambda item: item.window_at)]
        rows.sort(key=lambda row: (row["window_at"], row["metric_id"]))
        evidence = [_metric_id(row) for row in rows if row["phase"] in store.DETECTION_PHASES
                    and detection.from_at <= row["window_at"] <= detection.to_at - _METRIC_WINDOW]
        snapshot = {
            "detection": {**detection.model_dump(mode="json", by_alias=True), "evidence_refs": evidence},
            "metrics_before": {**(metrics_before or {}), "p95_ms": detection.p95_ms},
            "metrics_baseline": metrics_baseline,
        }
        store.add_incident(db, incident_id, failure_domain, simulation_id, test_mode, detection_rule, at, snapshot)
        if rows:
            store.link_metrics(db, incident_id, [row["metric_id"] for row in rows])
        store.append_event(db, incident_id, None, "open", at, "detector", None, "detected")
    return incident_id


def list_incidents(query: IncidentQuery) -> IncidentPage:
    end = query.to_at or now()
    start = query.from_at or (end - timedelta(days=7))
    if end < start or end - start > timedelta(days=31):
        raise ApiError(422, "VALIDATION_ERROR", "사건 조회 기간을 시간 순서대로 31일 이내로 지정해 주세요.")

    filters = """
        WHERE i.detected_at >= :start AND i.detected_at <= :end
          AND (CAST(:domain AS text) IS NULL OR i.failure_domain = :domain)
          AND (CAST(:status AS text) IS NULL OR i.status = :status)
          AND (NOT :active_only OR i.status <> 'closed')
          AND (CAST(:simulation AS text) IS NULL OR i.simulation_id = :simulation)
          AND (CAST(:test_mode AS boolean) IS NULL OR i.injected_test = :test_mode)
    """
    params = dict(start=start, end=end, domain=query.failure_domain, status=query.status, active_only=query.active_only,
                  simulation=query.simulation_id, test_mode=query.test_mode)
    direction = "ASC" if query.sort == "detected_at" else "DESC"
    with store.transaction(read_only=True) as db:
        total = store.row(db, "SELECT count(*) AS count FROM public.incident_logs i " + filters, **params)
        items = store.rows(db, """
            SELECT i.incident_id, i.failure_domain, i.status, i.detection_rule, i.detected_at,
                   i.closed_at, i.simulation_id, s.comparison_arm, i.injected_test AS test_mode,
                   o.final_mode, o.mttr_s,
                   (SELECT min(e.occurred_at) FROM public.incident_events e
                    WHERE e.incident_id = i.incident_id AND e.note = 'applied') AS recovery_started_at
            FROM public.incident_logs i
            LEFT JOIN public.load_simulations s USING (simulation_id)
            LEFT JOIN public.incident_outcomes o USING (incident_id)
        """ + filters + f"""
            ORDER BY i.detected_at {direction}, i.incident_id {direction} LIMIT :size OFFSET :offset
        """, **params, size=query.page_size, offset=(query.page - 1) * query.page_size)
    return IncidentPage(items=items, total=total["count"], page=query.page, page_size=query.page_size)


def _demo_route_comparison(
    db: Session, incident: dict, simulation: dict | None, latest_validation: dict | None,
) -> RouteRecoveryComparison | None:
    snapshot = incident["before_metrics"]
    baseline = snapshot.get("metrics_baseline") or {}
    if not incident["injected_test"] or baseline.get("festival_demo") not in {
        "DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2",
    } or simulation is None or simulation["code_version"] != "festival-provider-demo":
        return None

    detection = snapshot.get("detection") or {}
    after_metrics = latest_validation["after_metrics"] if latest_validation else {}
    before_refs = set(detection.get("evidence_refs") or [])
    after_refs = set(after_metrics.get("evidence_refs") or [])
    rows = store.metrics(
        db, simulation["started_at"],
        (latest_validation["validated_at"] if latest_validation else None) or incident["detected_at"],
        incident_id=incident["incident_id"], simulation_id=incident["simulation_id"],
    )
    comparison = RouteRecoveryComparison(before=[], after=[])
    for row in rows:
        ref = _metric_id(row)
        if not row["is_mock"]:
            continue
        if row["phase"] == "fault" and ref in before_refs:
            windows = comparison.before
        elif row["phase"] == "after_action" and ref in after_refs:
            windows = comparison.after
        else:
            continue
        offered = row["offered_requests"]
        completed = row["valid_completed_count"]
        p95 = row["p95_ms"] if completed else None
        windows.append(RouteRecoveryWindow(
            window_at=row["window_at"], p95_ms=p95,
            valid_route_rate=completed / offered if offered else None,
            offered_requests=offered, valid_completed_count=completed,
            has_latency_samples=completed > 0 and p95 is not None,
        ))
    return comparison


def incident_detail(incident_id: str) -> IncidentDetail:
    with store.transaction(read_only=True) as db:
        incident = _require_incident(db, incident_id)
        snapshot = incident["before_metrics"]
        simulation = store.simulation(db, incident["simulation_id"])
        outcome = store.row(db, "SELECT * FROM public.incident_outcomes WHERE incident_id = :iid", iid=incident_id)
        diagnosis = store.row(db, """
            SELECT * FROM public.incident_diagnostics WHERE incident_id = :iid
            ORDER BY created_at DESC, diagnostic_id DESC LIMIT 1
        """, iid=incident_id)
        plans = store.plans(db, incident_id)
        attempts = store.rows(db, """
            SELECT * FROM public.recovery_attempts WHERE incident_id = :iid
            ORDER BY action_enabled_at NULLS FIRST, created_at, attempt_id
        """, iid=incident_id)
        history = store.rows(db, """
            SELECT from_status AS "from", to_status AS "to", occurred_at AS at, actor, ref_id, note
            FROM public.incident_events WHERE incident_id = :iid ORDER BY event_id
        """, iid=incident_id)
        runs = store.rows(db, """
            SELECT agent_run_id, agent_name, model, prompt_version, status, started_at, ended_at
            FROM public.agent_runs WHERE incident_id = :iid ORDER BY started_at, agent_run_id
        """, iid=incident_id)
        latest_validation = next((attempt for attempt in reversed(attempts)
                                  if attempt["after_metrics"] is not None), None)
        after = latest_validation["after_metrics"] if latest_validation else None
        arm = simulation["comparison_arm"] if simulation else None
        return IncidentDetail(
            **incident, comparison_arm=arm,
            responder_type=(outcome["responder_type"] if outcome else
                            ("agent" if plans[-1]["decided_by"] == "recovery_agent" else "rule")
                            if plans else {"B0": "none", "B1": "rule", "A1": "agent"}.get(arm)),
            test_mode=incident["injected_test"], offered_load={
                key: simulation[key] for key in ("offered_requests", "concurrency", "unique_route_keys")
            } if simulation else None,
            detection=snapshot.get("detection"), metrics_baseline=snapshot.get("metrics_baseline"),
            metrics_before=snapshot.get("metrics_before", snapshot), metrics_after=after,
            route_recovery_comparison=_demo_route_comparison(db, incident, simulation, latest_validation),
            diagnosis=diagnosis, recovery_plans=plans, recovery_attempts=attempts, status_history=history,
            final_mode=outcome["final_mode"] if outcome else None, agent_runs=runs,
        )


def route_metrics(query: MetricsQuery) -> MetricsResult:
    at = now()
    with store.transaction(read_only=True) as db:
        incident = _require_incident(db, query.incident_id) if query.incident_id else None
        simulation = store.simulation(db, query.simulation_id)
        if query.simulation_id and simulation is None:
            raise ApiError(404, "SIMULATION_NOT_FOUND", "부하 시험을 찾을 수 없어요.")
        if incident and simulation and query.simulation_id != incident["simulation_id"]:
            raise ApiError(422, "VALIDATION_ERROR", "사건이 지정한 부하 시험에 속하지 않아요.")
        if incident:
            start = incident["detected_at"] - timedelta(minutes=5)
            end = incident["closed_at"] or at
        elif simulation:
            start, end = simulation["started_at"], simulation["ended_at"] or at
        else:
            end = query.to_at or at
            start = end - timedelta(minutes=15)
        max_period = timedelta(hours=24)
        if query.from_at is None and query.to_at is None:
            start = max(start, end - max_period)
        start, end = query.from_at or start, query.to_at or end
        if end < start or end - start > max_period:
            raise ApiError(422, "VALIDATION_ERROR", "지표 조회 구간은 시간 순서대로 24시간 이내로 지정해 주세요.")
        filters = dict(incident_id=query.incident_id, simulation_id=query.simulation_id, phase=query.phase)
        rows = store.metrics(db, start, end, **filters)
    series = _series(rows, query.window)
    detection_p95_ms = None
    if query.phase == "live" and query.window == "10s":
        from api.healing.metrics import monitoring_latencies, monitoring_threshold

        detection_p95_ms = monitoring_threshold()
        latencies = monitoring_latencies([point for point in series if not point.is_mock])
        for point in series:
            if point.metric_id in latencies:
                point.mean_ms, point.db_p95_ms = latencies[point.metric_id]
    return MetricsResult(detection_p95_ms=detection_p95_ms, window=query.window, from_at=start, to_at=end, filter=filters, summary=_summary(rows),
                         series=series, evidence_refs=[_metric_id(row) for row in rows],
                         p95_aggregation="max_of_windows" if query.window != "10s" else None)


def _diagnosis_impact(rows: Sequence[dict], detection: dict, start: datetime, end: datetime) -> dict:
    slot = timedelta(seconds=_WINDOW_SECONDS["10s"])
    complete = end - start == len(rows) * slot and all(
        row["window_at"] == start + index * slot for index, row in enumerate(rows)
    )
    counts = {name: sum(int(row[name]) for row in rows) for name in _IMPACT_COUNTS}
    offered = counts["offered_requests"]
    unique_keys = [row["unique_route_keys"] for row in rows]
    lower_bound = None
    if all(count is not None for count in unique_keys):
        # 창 사이에 겹치는 키도 각각 세므로 중복률의 하한만 구할 수 있다.
        unique_rate = _ratio(sum(int(count) for count in unique_keys), offered)
        if unique_rate is not None and 0 <= unique_rate <= 1:
            lower_bound = 1 - unique_rate
    return {
        "from": detection["from"], "to": detection["to"], "complete": complete,
        "metric_ids": [_metric_id(row) for row in rows], **counts,
        "valid_completed_rate": _ratio(counts["valid_completed_count"], offered),
        "error_rate": _ratio(counts["rejections"] + counts["timeouts"] + counts["errors"], offered),
        "duplicate_ratio_lower_bound": lower_bound,
        "duplicate_ratio_rule": "1 - sum(unique_route_keys)/sum(offered_requests)",
    }


def _diagnosis_baseline(rows: Sequence[dict], start: datetime, end: str) -> dict:
    counts = dict.fromkeys(_IMPACT_COUNTS)
    valid_rate = error_rate = None
    if rows:
        counts = {key: sum(row[key] for row in rows) for key in _IMPACT_COUNTS}
        offered = counts["offered_requests"]
        valid_rate = _ratio(counts["valid_completed_count"], offered)
        error_rate = _ratio(counts["rejections"] + counts["timeouts"] + counts["errors"], offered)
    maxima = {key: _max(rows, key) for key in _MAXIMA}
    for key in ("p95_ms", "internal_p95_ms", "upstream_p95_ms"):
        if maxima[key] is not None:
            maxima[key] = float(maxima[key])
    return {
        "from": start.isoformat(), "to": end,
        "complete": [row["window_at"] for row in rows] == [start + i * _METRIC_WINDOW for i in range(3)],
        "metric_ids": [_metric_id(row) for row in rows], **counts, **maxima,
        "valid_completed_rate": valid_rate, "error_rate": error_rate,
    }


def build_diagnosis_input(incident_id: str) -> dict | None:
    """원시 감지값, 대표 10초 지표, 장애 영향과 직전 30초 평상시 집계를 반환합니다."""
    with store.transaction(read_only=True) as db:
        incident = _require_incident(db, incident_id)
        detection = incident["before_metrics"].get("detection") or {}
        start, end = _detection_period(detection)
        if start is None or end is None:
            return None
        refs = set(detection["evidence_refs"])
        rows = [row for row in store.metrics(db, start, end, incident_id=incident_id)
                if row["phase"] in store.DETECTION_PHASES and _metric_id(row) in refs]
        if not rows:
            return None
        metric = rows[-1]
        impact = _diagnosis_impact(rows, detection, start, end)
        baseline_start = start - 3 * _METRIC_WINDOW
        baseline = _diagnosis_baseline(store.baseline_metrics(db, incident, baseline_start, start),
                                       baseline_start, detection["from"])
    point = _series([metric], "10s")[0].model_dump(mode="json")
    point["queue_depth"] = point.pop("queue_depth_max")
    return {**point, "incident_id": incident_id, "detection_rule": incident["detection_rule"],
            "detection": detection, "sample_count": detection["sample_count"],
            "p95_ms": detection["p95_ms"], "upstream_status": detection["upstream_status"],
            "evidence_refs": [_metric_id(metric)], "impact_30s": impact, "baseline_30s": baseline,
            "threshold_exceeded_for_s": detection.get("threshold_exceeded_for_s"),
            "configured_concurrency_limit": None,
            "configured_concurrency_limit_reason": "귀가 경로 서비스에 동시 처리 수 한도 설정이 없어요."}


def _check_evidence(db: Session, incident: dict, refs: Sequence[str]) -> None:
    start, end = _detection_period(incident["before_metrics"].get("detection") or {})
    if not store.evidence_matches(db, incident["incident_id"], set(refs), start, end):
        raise ApiError(400, "EVIDENCE_REQUIRED", "이 사건의 실제 진단 또는 관측 구간 지표 근거가 필요해요.")


def _check_agent(db: Session, incident_id: str, run_id: str | None, name: str) -> None:
    if run_id is not None and not store.agent_run_matches(db, incident_id, run_id, name):
        raise ApiError(422, "VALIDATION_ERROR", "이 사건에 완료된 Agent 실행을 연결해 주세요.")


def _claim_lost() -> ApiError:
    return ApiError(409, "INCIDENT_CLAIM_LOST", "사건 선점이 만료됐거나 다른 워커에 넘어갔어요.")


def _lock_incident_for_agent_write(db: Session, incident_id: str, claim_token: str | None) -> dict | None:
    # Lock the incident even when it has no claim row, so a first claim and an
    # unclaimed write cannot pass each other. Always lock incident before claim.
    incident = store.incident(db, incident_id, lock=True)
    claim = store.lock_incident_claim(db, incident_id) if incident is not None else None
    active = claim is not None and claim["active"]
    if claim_token is not None:
        if not active or claim["claim_token"] != claim_token:
            raise _claim_lost()
    elif active:
        raise ApiError(409, "INCIDENT_CLAIMED", "이 사건은 Agent 워커가 처리 중이에요.")
    return incident


def _validate_claim_lease(lease: timedelta) -> None:
    if not isinstance(lease, timedelta) or not timedelta(seconds=30) <= lease <= timedelta(hours=1):
        raise ApiError(422, "VALIDATION_ERROR", "사건 선점 시간은 30초에서 1시간 사이로 지정해 주세요.")


def claim_incident_for_agent(
    worker_id: str, *, lease: timedelta = _DEFAULT_CLAIM_LEASE, failure_domains: Sequence[str] | None = None,
    max_attempts: int = 3, max_hold: timedelta = timedelta(minutes=10),
) -> dict | None:
    """가장 오래된 미처리 사건의 선점을 커밋하고 워커에 넘깁니다."""
    if not isinstance(worker_id, str) or not 1 <= len(worker_id) <= 200:
        raise ApiError(422, "VALIDATION_ERROR", "워커 ID는 1~200자로 지정해 주세요.")
    _validate_claim_lease(lease)
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ApiError(422, "VALIDATION_ERROR", "사건 선점 횟수 상한은 1~10 사이의 정수로 지정해 주세요.")
    if not isinstance(max_hold, timedelta) or not lease <= max_hold <= timedelta(hours=1):
        raise ApiError(422, "VALIDATION_ERROR", "사건 선점 총 유지 시간은 선점 시간 이상, 1시간 이하로 지정해 주세요.")
    domains = list(failure_domains) if failure_domains is not None else None
    with store.transaction() as db:
        while (incident_id := store.lock_claim_candidate(db, domains, max_attempts)) is not None:
            claim = store.save_incident_claim(db, incident_id, worker_id, _id("ict"), lease, max_attempts, max_hold)
            if claim is not None:
                return claim
    return None


def renew_incident_claim(incident_id: str, claim_token: str, *, lease: timedelta = _DEFAULT_CLAIM_LEASE) -> dict:
    """유효한 선점의 만료 시각을 총 유지 시간 상한까지 연장합니다."""
    _validate_claim_lease(lease)
    if claim_token is None:
        raise _claim_lost()
    with store.transaction() as db:
        _lock_incident_for_agent_write(db, incident_id, claim_token)
        claim = store.extend_incident_claim(db, incident_id, lease)
        if claim is None:
            raise _claim_lost()
        return claim


def release_incident_claim(
    incident_id: str, claim_token: str, *, reason: str, retry_after: timedelta = timedelta(minutes=5),
) -> None:
    """현재 선점 토큰으로 해제합니다. 재호출은 첫 해제 기록을 보존합니다."""
    if not isinstance(retry_after, timedelta) or not timedelta(0) <= retry_after <= timedelta(hours=1):
        raise ApiError(422, "VALIDATION_ERROR", "사건 재시도 대기 시간은 0초에서 1시간 사이로 지정해 주세요.")
    with store.transaction() as db:
        store.incident(db, incident_id, lock=True)
        claim = store.lock_incident_claim(db, incident_id)
        if claim is None or claim["claim_token"] != claim_token:
            raise _claim_lost()
        if claim["released_at"] is None:
            store.release_incident_claim(db, incident_id, reason, retry_after)


def _validate_agent_run_id(run_id: str) -> None:
    if not isinstance(run_id, str) or not _AGENT_RUN_ID.fullmatch(run_id):
        raise ApiError(422, "VALIDATION_ERROR", "Agent 실행 ID 형식을 확인해 주세요.")


def _agent_run_time(record: Mapping, field: str) -> datetime:
    try:
        value = datetime.fromisoformat(record.get(field))
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        pass
    raise ApiError(422, "VALIDATION_ERROR", f"{field}에 시간대가 포함된 ISO 시각을 전달해 주세요.")


def record_agent_run(
    record: Mapping, *, agent_run_id: str | None = None, claim_token: str | None = None,
) -> dict:
    """완료된 사건 Agent 실행의 메타데이터를 저장하고 커밋된 영수증을 반환합니다."""
    if not isinstance(record, Mapping):
        raise ApiError(422, "VALIDATION_ERROR", "Agent 실행 기록을 객체로 전달해 주세요.")
    incident_id = record.get("incident_id")
    agent_name = record.get("agent_name")
    status = record.get("status")
    if not isinstance(incident_id, str) or not incident_id:
        raise ApiError(422, "VALIDATION_ERROR", "사건 ID를 전달해 주세요.")
    if agent_name not in ("diagnosis", "recovery") or status not in ("ok", "timeout", "failed", "schema_error"):
        raise ApiError(422, "VALIDATION_ERROR", "Agent 이름과 실행 상태를 확인해 주세요.")
    if agent_run_id is not None:
        _validate_agent_run_id(agent_run_id)
    started_at = _agent_run_time(record, "started_at")
    ended_at = _agent_run_time(record, "ended_at")
    if ended_at < started_at or ended_at > now() + timedelta(minutes=1):
        raise ApiError(422, "VALIDATION_ERROR", "Agent 실행 시각의 순서와 미래 시각 허용 범위를 확인해 주세요.")

    identity = dict(incident_id=incident_id, agent_name=agent_name, status=status,
                    started_at=started_at, ended_at=ended_at)
    metadata = {key: record.get(key) for key in ("model", "prompt_version", "tokens_in", "tokens_out", "cost_usd")}
    with store.transaction() as db:
        _incident_or_404(_lock_incident_for_agent_write(db, incident_id, claim_token))
        saved = None
        if agent_run_id is None:
            store.lock_key(db, f"agent-run:{incident_id}:{agent_name}:{started_at.isoformat()}")
            saved = store.agent_run_for_start(db, incident_id, agent_name, started_at)
        if saved is None:
            saved = store.add_agent_run(db, dict(agent_run_id=agent_run_id or _id("ar"), **identity, **metadata))
        if any(saved[field] != value for field, value in identity.items()):
            raise ApiError(409, "AGENT_RUN_CONFLICT", "이미 저장된 Agent 실행의 기록과 달라요.")
    return {key: saved[key] for key in ("incident_id", "agent_name", "agent_run_id", "status")}


def record_diagnosis(
    incident_id: str, *, verified_facts: dict, hypotheses: list, unknowns: list,
    evidence_refs: Sequence[str], affected_features: Sequence[str] = (), agent_run_id: str | None = None,
    claim_token: str | None = None,
) -> str:
    """확인한 사실·가설·미확인 항목과 같은 사건 근거를 저장하고 diag_ ID를 돌려줍니다."""
    with store.transaction() as db:
        incident = _incident_or_404(_lock_incident_for_agent_write(db, incident_id, claim_token))
        params = dict(iid=incident_id, run=agent_run_id, facts=json.dumps(verified_facts),
                      hypotheses=json.dumps(hypotheses), unknowns=json.dumps(unknowns),
                      affected=list(affected_features), refs=list(evidence_refs))
        if agent_run_id is not None:
            _check_agent(db, incident_id, agent_run_id, "diagnosis")
            existing = store.diagnosis_for_run(db, params)
            if existing is not None:
                if not existing["same_content"]:
                    raise ApiError(409, "DIAGNOSIS_CONFLICT", "이미 저장된 Agent 실행의 진단 내용과 달라요.")
                return existing["diagnostic_id"]
        _require_open(incident)
        _check_evidence(db, incident, evidence_refs)
        diagnostic_id = _id("diag")
        store.add_diagnosis(db, dict(did=diagnostic_id, **params))
        status = "diagnosing" if incident["status"] == "open" else incident["status"]
        _event(db, incident, status, now(), "diagnosis_recorded", diagnostic_id)
    return diagnostic_id


class RecoveryPolicy(Protocol):
    def evaluate(
        self, incident: dict, simulation: dict | None, *, active: list[ActiveAction],
        attempts_used: int, evaluated_at: datetime,
    ) -> AllowedActions: ...


class MockA2Policy:
    def evaluate(self, incident, simulation, *, active, attempts_used, evaluated_at) -> AllowedActions:
        detection = incident["before_metrics"].get("detection") or {}
        a2 = (
            incident["injected_test"] and incident["failure_domain"] == "internal_route"
            and simulation is not None and simulation["scenario"] == "unique_keys"
            and detection.get("sample_status") == "valid"
            and detection.get("upstream_status") == "normal"
            and (detection.get("p95_ms") or 0) > 3000 and detection.get("threshold_exceeded_for_s", 0) >= 30
        )
        a1 = (
            incident["injected_test"] and incident["failure_domain"] == "internal_route"
            and simulation is not None and simulation["scenario"] == "duplicate_keys"
            and simulation["code_version"] == "local-live-trial"
            and detection.get("sample_status") == "valid"
            and detection.get("upstream_status") == "normal"
            and (detection.get("p95_ms") or 0) > 3000 and detection.get("threshold_exceeded_for_s", 0) >= 30
        )
        crowd = (incident["injected_test"] and incident["failure_domain"] == "crowd_upstream"
                 and simulation is not None and simulation["code_version"] in {"local-crowd-trial", "local-compound-trial"}
                 and bool(detection.get("failures")) and bool(incident["before_metrics"].get("metrics_baseline")))
        compound = (
            crowd and simulation["code_version"] == "local-compound-trial"
            and (detection.get("route_p95_ms") or 0) > 3000 and (detection.get("route_threshold_seconds") or 0) >= 30
        )
        demo = (incident["before_metrics"].get("metrics_baseline") or {}).get("festival_demo")
        demo_version = simulation["code_version"] if simulation is not None else None
        demo_supplier = (incident["injected_test"] and demo_version == "festival-provider-demo"
                         and demo in {"DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2"}
                         and sum((detection.get("failures") or {}).values()) >= 2
                         and (demo.startswith("DEMO_B") or compound or (
                             (detection.get("route_p95_ms") or 0) > 3000
                             and (detection.get("route_threshold_seconds") or 0) >= 30)))
        demo_protection = a2 and demo == "DEMO_A2" and demo_version == "local-live-trial" and attempts_used >= 1
        failures = detection.get("failures") or {}
        retry = crowd and not compound and failures.get("server_error", 0) >= 2
        breaker = crowd and not compound and failures.get("rate_limited", 0) >= 2
        allowed = []
        denied = {
            "bounded_retry": "반복된 서버 오류 관측이 필요합니다.",
            "circuit_breaker": "반복된 호출 제한 관측과 유효한 관측값이 필요합니다.",
            "singleflight_enable": "독립 토글 준비 전",
            "safe_degrade": "현재 유효 경로 제공을 유지할 수 있음" if a2 else "이번 사건의 허용 범위 밖",
            "valid_cache_serve": "이번 사건의 허용 범위 밖",
            "fallback_provider_switch": "외부 공급원 장애 근거 없음",
            "rollback": "활성 조치의 원복은 실행기가 처리함" if active else "켜진 조치 없음",
        }
        if demo_supplier or demo_protection:
            action = "fallback_provider_switch" if demo in {"DEMO_B1", "DEMO_C1"} else "safe_degrade"
            denied.pop(action)
            allowed.append(AllowedAction(action=action, preconditions={"isolated_trial": True},
                                         limits={"max_minutes": 5}, rollback_if=_ROLLBACK))
        elif compound:
            denied.pop("safe_degrade")
            allowed.append(AllowedAction(action="safe_degrade", preconditions={"fresh_cache": True, "route_overload": True},
                                         limits={"max_minutes": 5}, rollback_if=_ROLLBACK))
        elif retry:
            denied.pop("bounded_retry")
            allowed.append(AllowedAction(action="bounded_retry", preconditions={"transient_failure": True},
                                         limits={"max_minutes": 1}, rollback_if=_ROLLBACK))
        elif breaker:
            denied.pop("circuit_breaker")
            allowed.append(AllowedAction(action="circuit_breaker", preconditions={"fresh_cache": True, "rate_limit_observed": True},
                                         limits={"max_minutes": 1}, rollback_if=_ROLLBACK))
        elif crowd:
            denied.pop("valid_cache_serve")
            allowed.append(AllowedAction(action="valid_cache_serve", preconditions={"fresh_cache": True},
                                         limits={"max_minutes": 5}, rollback_if=_ROLLBACK))
        if a1:
            denied.pop("singleflight_enable")
            allowed.append(AllowedAction(action="singleflight_enable", preconditions={"upstream_p95_normal": True},
                                         limits={"max_minutes": 5}, rollback_if=_ROLLBACK))
        if a2 and not demo_protection:
            allowed.append(AllowedAction(action="bounded_queue_adjust", preconditions={"upstream_p95_normal": True},
                                         limits={"max_minutes": 5}, rollback_if=_ROLLBACK))
        else:
            denied["bounded_queue_adjust"] = "A-2 모의 사건의 감지·공급원 정상 조건을 충족하지 않음"
        return AllowedActions(
            incident_id=incident["incident_id"], failure_domain=incident["failure_domain"],
            policy_version="w48-v1", evaluated_at=evaluated_at, active_actions=active, allowed=allowed,
            not_allowed=[dict(action=action, reason=reason) for action, reason in denied.items()],
            limits=dict(max_active_actions=1, max_attempts_per_incident=3, attempts_used=min(attempts_used, 3)),
        )


def _receipt(plan: dict) -> dict:
    return {**{key: plan[key] for key in ("plan_id", "incident_id", "decided_by", "policy_verdict", "attempt_id")},
            "execution": "scheduled_by_policy_gate" if plan["attempt_id"] else "not_scheduled"}


def _check_limits(policy: AllowedActions, pending: int) -> None:
    if pending or len(policy.active_actions) >= policy.limits.max_active_actions:
        raise ApiError(409, "DUPLICATE_PLAN", "이 사건에는 진행 중인 예약 또는 조치가 있어요.")
    if policy.limits.attempts_used >= policy.limits.max_attempts_per_incident:
        raise ApiError(409, "POLICY_LIMIT_EXCEEDED", "이 사건에서 허용한 시도 횟수를 모두 사용했어요.")


def _stop_condition(action: str, stop: StopCondition | None, policy: AllowedActions) -> StopCondition:
    allowed = next((item for item in policy.allowed if item.action == action), None)
    if allowed is None:
        raise ApiError(403, "ACTION_NOT_ALLOWED", "현재 정책에서 허용하지 않는 조치예요.")
    limit = allowed.limits["max_minutes"]
    if stop and stop.max_minutes > limit:
        raise ApiError(409, "POLICY_LIMIT_EXCEEDED", "조치 실행 시간 한도를 넘겼어요.")
    return stop or StopCondition(max_minutes=limit, rollback_if=allowed.rollback_if)


def _require_reservation(db: Session, attempt_id: str, *, lock: bool = False) -> tuple[dict, dict]:
    reservation = store.reservation(db, attempt_id)
    if reservation is None:
        raise ApiError(404, "ATTEMPT_NOT_FOUND", "복구 예약을 찾을 수 없어요.")
    incident = _require_incident(db, reservation["incident_id"], lock=lock)
    if lock:
        reservation = store.reservation(db, attempt_id)
    return incident, reservation


def _finish_unapplied_reservation(db: Session, incident: dict, attempt_id: str,
                                  status: Literal["cancelled", "failed"], at: datetime, note: str) -> None:
    store.set_reservation_status(db, attempt_id, status, at)
    incident_status = incident["status"]
    if incident_status == "recovering" and store.latest_validation(db, incident["incident_id"]) is not None:
        incident_status = "validating"
    _event(db, incident, incident_status, at, note, attempt_id)


class HealingService:
    """A18 판정과 A19 제출·선점 시 재판정의 정책 주입 지점."""

    def __init__(self, policy: RecoveryPolicy):
        self.policy = policy

    def _evaluate(self, db: Session, incident: dict, *, exclude: str = "") -> tuple[AllowedActions, int]:
        active, pending, used = store.policy_state(db, incident["incident_id"], exclude=exclude)
        simulation = store.simulation(db, incident["simulation_id"])
        # Only the original, explicitly enabled local trials need the legacy
        # actions. Injected load tests and external incidents still use W48;
        # in particular, never replace a caller-supplied policy revision.
        use_legacy = type(self.policy) is W48RecoveryPolicy and (
            self.policy.policy_version == POLICY_VERSION
            and incident["injected_test"] is True
            and simulation is not None
            and simulation.get("code_version") in {
                "local-live-trial", "local-crowd-trial", "local-compound-trial",
            }
            and os.getenv("APP_ENV") == "local"
            and os.getenv("HEALING_LAB_ENABLED") == "true"
            and os.getenv("ROUTE_PROVIDER") == "mock"
            and os.getenv("DB_HOST") == "db"
        )
        policy = MockA2Policy() if use_legacy else self.policy
        return policy.evaluate(incident, simulation,
                                    active=[ActiveAction.model_validate(item) for item in active],
                                    attempts_used=used, evaluated_at=now()), pending

    def allowed_actions(self, incident_id: str) -> AllowedActions:
        with store.transaction(read_only=True) as db:
            incident = _require_incident(db, incident_id)
            _require_open(incident)
            return self._evaluate(db, incident)[0]

    def submit_plan(
        self, incident_id: str, plan: RecoveryPlanInput, *, idempotency_key: UUID, submitted_by: UUID,
        request_id: str, agent_run_id: str | None = None, claim_token: str | None = None,
    ) -> dict:
        """인증된 제출 주체와 추적 ID를 받아 계획을 기록합니다. 내부 호출만 Agent 실행 ID를 전달합니다."""
        body = plan.model_dump(mode="json")
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        key = str(idempotency_key)
        with store.transaction() as db:
            store.lock_key(db, key)
            incident = _lock_incident_for_agent_write(db, incident_id, claim_token)
            existing = store.plan_for_key(db, key)
            if existing is not None:
                if (existing["incident_id"], existing["submitted_by"], existing["request_body_hash"]) != (
                    incident_id, submitted_by, digest
                ) or (agent_run_id is not None and agent_run_id != existing["agent_run_id"]):
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT", "이미 다른 제출에 사용한 멱등 키예요.")
                _check_agent(db, incident_id, agent_run_id, "recovery")
                return _receipt(existing)

            incident = _incident_or_404(incident)
            try:
                _check_agent(db, incident_id, agent_run_id, "recovery")
                if agent_run_id is not None and store.plan_uses_agent_run(db, agent_run_id):
                    raise ApiError(409, "AGENT_RUN_ALREADY_SUBMITTED", "이미 계획에 연결된 Recovery 실행이에요.")
                _require_open(incident)
                _check_evidence(db, incident, plan.evidence_refs)
                policy, pending = self._evaluate(db, incident)
                if plan.decision == "select":
                    _check_limits(policy, pending)
                    stop = _stop_condition(plan.action, plan.stop_condition, policy).model_dump()
                else:
                    stop = body["stop_condition"]
            except ApiError as rejected:
                actor = "recovery_agent" if agent_run_id is not None else "operator"
                _event(db, incident, incident["status"], now(), rejected.code, request_id, actor=actor)
                error = rejected
            else:
                plan_id = _id("rp")
                attempt_id = _id("ra") if plan.decision == "select" else None
                source = "recovery_agent" if agent_run_id else "rule_policy"
                store.add_plan(db, dict(
                    **{field: body[field] for field in ("decision", "action", "evidence_refs")},
                    plan_id=plan_id, incident_id=incident_id, agent_run_id=agent_run_id,
                    key=key, decided_by=source, rejected_actions=json.dumps(body["rejected_actions"]),
                    reasons=json.dumps(body["reasons"]), stop_condition=json.dumps(stop) if stop else None,
                    body_hash=digest, submitted_by=submitted_by, request_id=request_id, policy_version=policy.policy_version,
                ))
                at = now()
                if attempt_id:
                    store.add_reservation(db, attempt_id, plan_id, incident_id, at)
                    if incident["status"] == "open":
                        _event(db, incident, "diagnosing", at, "evidence_checked", plan_id)
                    _event(db, incident, "recovering", at, "reserved", attempt_id, actor=source)
                else:
                    _event(db, incident, incident["status"], at, plan.decision, plan_id, actor=source)
                return _receipt(dict(plan_id=plan_id, incident_id=incident_id, decided_by=source,
                                     policy_verdict="allowed", attempt_id=attempt_id))
        raise error

    def claim_reservation(self, attempt_id: str) -> dict | None:
        """예약을 한 실행기에 배정합니다. 이미 선점·적용됐거나 정책이 바뀌면 None."""
        with store.transaction() as db:
            incident, reservation = _require_reservation(db, attempt_id, lock=True)
            if reservation["status"] != "reserved":
                return None
            try:
                _require_open(incident)
                policy, pending = self._evaluate(db, incident, exclude=attempt_id)
                _check_limits(policy, pending)
                _stop_condition(reservation["action"], StopCondition.model_validate(reservation["stop_condition"]), policy)
                if policy.policy_version != reservation["policy_version"]:
                    raise ApiError(409, "POLICY_CHANGED", "예약 시점과 정책 버전이 달라졌어요.")
                _check_evidence(db, incident, reservation["evidence_refs"])
            except ApiError as error:
                _finish_unapplied_reservation(db, incident, attempt_id, "cancelled", now(), error.code)
                return None
            at = now()
            store.set_reservation_status(db, attempt_id, "claimed", at)
            _event(db, incident, "recovering", at, "claimed", attempt_id)
            return {**reservation, "status": "claimed", "claimed_at": at}


# HTTP and worker admission use the same W48 policy.
healing_service = HealingService(W48RecoveryPolicy())


def submit_agent_plan(
    incident_id: str, plan: RecoveryPlanInput | dict, *, agent_run_id: str, submitted_by: UUID,
    idempotency_key: UUID, request_id: str, claim_token: str | None = None,
) -> dict:
    """신뢰된 워커가 서비스 신원으로 완료된 Recovery 실행의 계획을 제출합니다."""
    _validate_agent_run_id(agent_run_id)
    if not isinstance(submitted_by, UUID):
        raise ApiError(422, "VALIDATION_ERROR", "자동 제출의 서비스 신원 UUID를 전달해 주세요.")
    if not isinstance(idempotency_key, UUID):
        raise ApiError(422, "VALIDATION_ERROR", "자동 제출의 멱등 키 UUID를 전달해 주세요.")
    try:
        plan = RecoveryPlanInput.model_validate(plan)
    except ValidationError:
        raise ApiError(422, "VALIDATION_ERROR", "자동 제출의 복구 계획 형식을 확인해 주세요.") from None
    return healing_service.submit_plan(
        incident_id, plan, agent_run_id=agent_run_id, submitted_by=submitted_by,
        idempotency_key=idempotency_key, request_id=request_id, claim_token=claim_token,
    )


def get_reservation(attempt_id: str) -> dict:
    """실행기가 재시작 후 확인할 예약 상태·조치·기록된 적용 시각을 반환합니다."""
    with store.transaction(read_only=True) as db:
        return _require_reservation(db, attempt_id)[1]


def list_pending_reservations(
    *, statuses: Sequence[str] = _PENDING_RESERVATION_STATUSES, limit: int = 50,
) -> list[dict]:
    """예약 순서대로 미처리 조치와 적용 확인 정보를 조회합니다."""
    selected = list(statuses)
    if any(status not in _PENDING_RESERVATION_STATUSES for status in selected):
        raise ApiError(422, "VALIDATION_ERROR", "미처리 예약 상태는 reserved 또는 claimed로 지정해 주세요.")
    if type(limit) is not int or limit < 1:
        raise ApiError(422, "VALIDATION_ERROR", "예약 조회 개수는 1개 이상으로 지정해 주세요.")
    with store.transaction(read_only=True) as db:
        return store.pending_reservations(db, selected, limit)


def record_application(attempt_id: str, *, enabled_at: datetime) -> dict:
    """같은 ID의 실제 적용을 확인한 실행기가 호출합니다. 재호출은 원래 시도 행을 반환합니다."""
    with store.transaction() as db:
        incident, reservation = _require_reservation(db, attempt_id, lock=True)
        attempt = store.attempt(db, attempt_id)
        if attempt is not None:
            return attempt
        _require_open(incident)
        if reservation["status"] != "claimed":
            raise ApiError(409, "ATTEMPT_NOT_CLAIMED", "먼저 복구 예약을 선점해 주세요.")
        if enabled_at < reservation["claimed_at"]:
            raise ValueError("적용 시각이 예약 선점 전입니다.")
        store.add_attempt(db, reservation, enabled_at)
        store.set_reservation_status(db, attempt_id, "applied", enabled_at)
        _event(db, incident, "recovering", enabled_at, "applied", attempt_id)
        return store.attempt(db, attempt_id)


def record_application_failure(attempt_id: str, *, failed_at: datetime) -> None:
    """조치가 켜진 적 없음을 확인한 경우만 실패 처리합니다. 불확실하면 claimed로 둡니다."""
    with store.transaction() as db:
        incident, reservation = _require_reservation(db, attempt_id, lock=True)
        if reservation["status"] == "failed":
            return
        if reservation["status"] != "claimed" or failed_at < reservation["claimed_at"]:
            raise ApiError(409, "ATTEMPT_NOT_CLAIMED", "선점 상태와 실패 시각을 확인해 주세요.")
        _finish_unapplied_reservation(db, incident, attempt_id, "failed", failed_at, "application_failed")


def _lock_attempt(db: Session, attempt_id: str) -> tuple[dict, dict]:
    incident, _ = _require_reservation(db, attempt_id, lock=True)
    attempt = store.attempt(db, attempt_id)
    if attempt is None:
        raise ApiError(409, "ATTEMPT_NOT_APPLIED", "조치 적용 기록이 필요해요.")
    return incident, attempt


def record_validation(
    attempt_id: str, *, validated_at: datetime, result: Literal["improved", "no_effect", "worse"],
    stop_reason: Literal["improved", "no_effect", "worse", "time_limit", "no_allowed_action"],
    after_metrics: dict, metrics: Sequence[RouteMetricInput] = (),
) -> dict:
    """실행기가 같은 부하 재측정·판정을 저장합니다. 추가 10초 행은 after_action 지표입니다."""
    with store.transaction() as db:
        incident, attempt = _lock_attempt(db, attempt_id)
        if attempt["validation_result"] != "pending":
            return attempt
        _require_open(incident)
        if result in {"no_effect", "worse"} and attempt["action_disabled_at"] is None:
            raise ApiError(409, "ROLLBACK_NOT_RECORDED", "실패 판정을 확정하기 전에 원복을 기록해 주세요.")
        enabled_at = attempt["action_enabled_at"]
        if validated_at < enabled_at or any(
            row.phase != "after_action" or row.is_mock != incident["injected_test"]
            or row.window_at < enabled_at or row.window_at + timedelta(seconds=10) > validated_at
            for row in metrics
        ):
            raise ValueError("재검증 시각과 적용 뒤 지표 구간을 확인해 주세요.")
        refs = [f"rqm_{store.add_metric(db, row, incident['simulation_id'], incident['incident_id'])}"
                for row in metrics]
        store.add_validation(db, attempt_id, result, stop_reason, {**after_metrics, "evidence_refs": refs},
                             validated_at, attempt["action_disabled_at"], attempt["rollback_reason"])
        _event(db, incident, "validating", validated_at, "validated", attempt_id)
        return store.attempt(db, attempt_id)


def record_rollback(attempt_id: str, *, disabled_at: datetime, reason: str) -> None:
    """실행기가 확인한 실제 해제 시각과 이유를 기록합니다. 이미 기록했으면 그대로 둡니다."""
    with store.transaction() as db:
        incident, attempt = _lock_attempt(db, attempt_id)
        if attempt["action_disabled_at"] is not None:
            return
        if disabled_at < attempt["action_enabled_at"] or not reason.strip():
            raise ValueError("조치 해제 시각과 이유를 확인해 주세요.")
        if attempt["validation_result"] in {"no_effect", "worse"}:
            # 008은 improved 이외의 판정 이후 수정을 막습니다. 이 경우 원복을 먼저 기록합니다.
            raise ApiError(409, "ROLLBACK_NOT_RECORDED", "실패 판정을 확정하기 전에 원복을 기록해 주세요.")
        store.disable_attempt(db, attempt_id, disabled_at, reason)
        _event(db, incident, incident["status"], disabled_at, "disabled", attempt_id)


def record_local_injection_release(incident_id: str, *, at: datetime,
                                   reason: Literal["manual", "automatic", "completed", "failed"]) -> None:
    """Record injection release separately from recovery and validation."""
    with store.transaction() as db:
        incident = _require_incident(db, incident_id, lock=True)
        simulation = store.simulation(db, incident["simulation_id"])
        if not incident["injected_test"] or not simulation or simulation["code_version"] not in {"local-live-trial", "local-crowd-trial", "local-compound-trial", "festival-provider-demo"}:
            raise ValueError("Only an isolated local trial can record injection release")
        _event(db, incident, incident["status"], at, f"injection_released_{reason}")


def finish_unapplied_local_trial(incident_id: str) -> None:
    """Close a locally injected incident that stopped before applying a strategy."""
    with store.transaction() as db:
        incident = _require_incident(db, incident_id, lock=True)
        if not incident["injected_test"] or incident["status"] not in {"open", "diagnosing"}:
            return
        simulation = store.simulation(db, incident["simulation_id"])
        if not simulation or simulation["code_version"] not in {"local-live-trial", "local-crowd-trial", "local-compound-trial", "festival-provider-demo"}:
            return
        at = now()
        store.add_outcome(db, {"iid": incident_id, "mode": "unresolved", "responder": "none", "ui_mode": "unavailable",
                              "verified": 0, "offered": 0, "mttr": None, "at": at,
                              "refs": incident["before_metrics"].get("detection", {}).get("evidence_refs", [])})
        _event(db, incident, "closed", at, "closed")


def close_incident(
    incident_id: str, *, attempt_id: str, closed_at: datetime,
    final_mode: Literal["normal_recovered", "valid_cache", "alternate_source", "degraded", "unresolved"], offered_requests: int,
    verified_route_count: int, ui_data_mode: str,
) -> None:
    """같은 사건에서 재검증을 완료한 시도로 모의 A-2의 종료 결과를 한 번 기록합니다."""
    with store.transaction() as db:
        incident, attempt = _lock_attempt(db, attempt_id)
        if incident["incident_id"] != incident_id:
            raise ApiError(404, "ATTEMPT_NOT_FOUND", "이 사건의 복구 시도를 찾을 수 없어요.")
        if incident["status"] == "closed":
            return
        simulation = store.simulation(db, incident["simulation_id"])
        isolated = (incident["injected_test"] and simulation and
                    (incident["before_metrics"].get("metrics_baseline") or {}).get("festival_demo"))
        if (incident["status"] != "validating" or attempt_id != store.latest_validation(db, incident_id)
                or attempt["validated_at"] is None or closed_at < attempt["validated_at"]
                or (final_mode in {"normal_recovered", "valid_cache", "alternate_source", "degraded"} and attempt["validation_result"] != "improved")
                or (final_mode == "degraded" and (attempt["action"] != "safe_degrade"
                                                 or (incident["failure_domain"] != "crowd_upstream" and not isolated)))
                or (final_mode == "alternate_source" and (
                    isolated not in {"DEMO_B1", "DEMO_C1"} or attempt["action"] != "fallback_provider_switch"))
                or (final_mode == "valid_cache" and (incident["failure_domain"] != "crowd_upstream"
                                                   or attempt["action"] not in {"valid_cache_serve", "circuit_breaker"}))
                or (final_mode == "unresolved" and attempt["action_disabled_at"] is None)):
            raise ApiError(409, "VALIDATION_REQUIRED", "이 사건의 조치·재검증 결과를 확인해 주세요.")
        if not 0 <= verified_route_count <= offered_requests:
            raise ValueError("종료 시 제공·유효 완료 건수를 확인해 주세요.")
        reservation = store.reservation(db, attempt_id)
        refs = list(dict.fromkeys(
            incident["before_metrics"].get("detection", {}).get("evidence_refs", [])
            + attempt["after_metrics"].get("evidence_refs", [])
        ))
        store.add_outcome(db, dict(
            iid=incident_id, mode=final_mode, responder="agent" if reservation["decided_by"] == "recovery_agent" else "rule",
            ui_mode=ui_data_mode, verified=verified_route_count, offered=offered_requests,
            mttr=(int((closed_at - incident["detected_at"]).total_seconds())
                  if final_mode == "normal_recovered" else None), refs=refs, at=closed_at,
        ))
        _event(db, incident, "closed", closed_at, "closed", attempt_id)
