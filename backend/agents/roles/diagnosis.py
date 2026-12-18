"""Read-only structured diagnosis for route overload incidents."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
import math
import re
from typing import Any


Judge = Callable[[dict[str, Any]], Mapping[str, Any]]
_BASELINE_METRICS = (
    "offered_requests", "valid_completed_rate", "error_rate", "p95_ms",
    "internal_p95_ms", "upstream_p95_ms", "queue_depth_max", "inflight_max",
)


def _baseline_facts(value: Any) -> dict[str, int | float] | None:
    if not isinstance(value, Mapping) or value.get("complete") is not True:
        return None
    metrics = {
        key: observed for key in _BASELINE_METRICS
        if type(observed := value.get(key)) in (int, float) and math.isfinite(observed) and observed >= 0
    }
    if not metrics.get("offered_requests") or "p95_ms" not in metrics:
        return None
    return metrics


def _baseline_evidence(value: Mapping[str, Any]) -> dict[str, Any]:
    refs = value.get("metric_ids")
    if (
        not isinstance(refs, list) or len(refs) != 3
        or any(not isinstance(ref, str) or not re.fullmatch(r"rqm_[0-9]+", ref) for ref in refs)
        or len(set(refs)) != 3
    ):
        return {}
    try:
        start, end = (datetime.fromisoformat(value[key]) for key in ("from", "to"))
        if start.utcoffset() is None or end.utcoffset() is None or end - start != timedelta(seconds=30):
            return {}
    except (KeyError, TypeError, ValueError):
        return {}
    return {"complete": True, "from": start.isoformat(), "to": end.isoformat(), "metric_ids": list(refs)}


_IMPACT_COUNTS = ("offered_requests", "valid_completed_count", "rejections", "timeouts")


def summarize_route_impact(incident: Mapping[str, Any]) -> dict[str, Any]:
    """Report observed impact without inventing a low/high severity threshold."""
    supplied = {name: incident[name] for name in _IMPACT_COUNTS if name in incident}
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0
           for value in supplied.values()):
        raise ValueError("invalid impact count")
    if len(supplied) != len(_IMPACT_COUNTS) or supplied["offered_requests"] == 0:
        return {"status": "unconfirmed", "severity": "unclassified"}
    offered = supplied["offered_requests"]
    if any(supplied[name] > offered for name in _IMPACT_COUNTS[1:]):
        raise ValueError("impact count exceeds offered requests")
    completed = supplied["valid_completed_count"]
    return {"status": "measured", "severity": "unclassified",
            "offered_requests": offered, "valid_completed_count": completed,
            "not_valid_completed_count": offered - completed,
            "valid_completed_rate": completed / offered,
            "rejections": supplied["rejections"], "timeouts": supplied["timeouts"]}


def diagnose_crowd_failure(incident_id: str, metric_id: str, failures: Mapping[str, int],
                           sample_count: int, judge: Judge, *, route_p95_ms: float | None = None) -> dict[str, Any]:
    """Evaluate observed provider and response failures without the injection configuration."""
    kinds = {"connect", "server_error", "timeout", "rate_limited", "stale", "unavailable"}
    facts = {"crowd_failures": dict(failures), "sample_count": sample_count}
    if route_p95_ms is not None:
        if type(route_p95_ms) not in (int, float) or not math.isfinite(route_p95_ms) or route_p95_ms < 0:
            return {"incident_id": incident_id, "decision": "defer", "reason": "invalid_metric"}
        facts["route_p95_ms"] = route_p95_ms
    base = {"incident_id": incident_id, "facts": facts, "evidence_refs": [metric_id]}
    if (not failures or failures.keys() - kinds or any(type(value) is not int or value < 0 for value in failures.values())
            or not 0 < sum(failures.values()) <= sample_count):
        return {**base, "decision": "defer", "reason": "invalid_metric"}
    try:
        result = judge({"incident_id": incident_id, "metric_id": metric_id, "facts": facts})
    except Exception:
        return {**base, "decision": "defer", "reason": "judge_unavailable"}
    if not isinstance(result, Mapping) or result.get("cause") != "crowd_upstream" or result.get("evidence_refs") != [metric_id]:
        return {**base, "decision": "defer", "reason": "unsupported_cause"}
    return {**base, "decision": "diagnosed", "cause": "crowd_upstream", "reason": str(result.get("reason", ""))[:300]}


def diagnose_route_overload(incident: Mapping[str, Any], judge: Judge) -> dict[str, Any]:
    incident_id = incident.get("incident_id")
    metric_id = incident.get("metric_id")
    samples = incident.get("sample_count")
    if not isinstance(incident_id, str) or not incident_id:
        raise ValueError("incident_id is required")
    if not isinstance(metric_id, str) or not metric_id:
        raise ValueError("metric_id is required")
    if not isinstance(samples, int) or isinstance(samples, bool) or samples < 30:
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "insufficient_sample", "evidence_refs": [metric_id]}

    # Route bodies, addresses, tokens, and upstream text stay out of the judge.
    allowed = ("duplicate_ratio", "duplicate_ratio_lower_bound", "internal_p95_ms", "upstream_p95_ms",
               "queue_depth", "inflight_max", "upstream_status", "sample_count",
               "threshold_exceeded_for_s", "configured_concurrency_limit", *_IMPACT_COUNTS)
    facts = {key: incident[key] for key in allowed if key in incident}
    baseline_input = incident.get("baseline_30s")
    baseline = _baseline_facts(baseline_input)
    if baseline is not None:
        facts["baseline_30s"] = baseline
    p95 = incident.get("p95_ms")
    if p95 is not None:
        if type(p95) not in (int, float) or not math.isfinite(p95) or p95 < 0:
            return {"incident_id": incident_id, "decision": "defer",
                    "reason": "invalid_metric", "evidence_refs": [metric_id]}
        facts["p95_ms"] = p95
    # Only the trusted snapshot adapter adds these observation labels. Copy a
    # fixed schema rather than forwarding arbitrary caller metadata to a model.
    scope = incident.get("observation_scope")
    if isinstance(scope, Mapping) and scope == {
        "detection_window_seconds": 30, "representative_window_seconds": 10,
        "impact_window_seconds": 30 if "offered_requests" in facts else None,
        "internal_upstream_latency_and_queue": "representative_10s",
        "internal_latency_measurement": "w49_observed_db_work_only",
        "queue_depth_measurement": "unavailable",
        "duplicate_ratio_meaning": "lower_bound_not_exact",
    }:
        if type(p95) not in (int, float) or not math.isfinite(p95) or p95 < 0:
            return {"incident_id": incident_id, "decision": "defer",
                    "reason": "invalid_metric", "evidence_refs": [metric_id]}
        facts["detection_p95_ms_30s"] = p95
        facts["observation_scope"] = dict(scope)
    try:
        impact = summarize_route_impact(incident)
    except ValueError:
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "invalid_metric", "evidence_refs": [metric_id]}
    duplicate_ratio = facts.get("duplicate_ratio")
    if duplicate_ratio is not None and (
        isinstance(duplicate_ratio, bool)
        or not isinstance(duplicate_ratio, (int, float))
        or not math.isfinite(duplicate_ratio)
        or not 0 <= duplicate_ratio <= 1
    ):
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "invalid_metric", "evidence_refs": [metric_id]}
    try:
        result = judge({"incident_id": incident_id, "metric_id": metric_id, "facts": facts})
    except Exception:
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "judge_unavailable", "evidence_refs": [metric_id]}
    if not isinstance(result, Mapping):
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "invalid_judgment", "evidence_refs": [metric_id]}
    cause = result.get("cause")
    refs = result.get("evidence_refs")
    if not isinstance(cause, str) or cause not in {"duplicate_work", "capacity", "route_upstream", "uncertain"} or (
        not isinstance(refs, list) or metric_id not in refs or
        any(ref != metric_id for ref in refs)
    ):
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "invalid_judgment", "evidence_refs": [metric_id]}
    # W48's R1 prerequisite is duplicate_ratio >= 0.5. A model cannot turn
    # an A-2-style mostly unique load (or a missing ratio) into A-1 evidence.
    if cause == "duplicate_work" and (
        duplicate_ratio is None or duplicate_ratio < 0.5
    ):
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "unsupported_cause", "evidence_refs": [metric_id]}
    if baseline is not None and isinstance(baseline_input, Mapping):
        facts = {**facts, "baseline_30s": {**baseline, **_baseline_evidence(baseline_input)}}
    return {"incident_id": incident_id, "decision": "diagnosed", "cause": cause,
            "reason": str(result.get("reason", ""))[:300], "facts": facts,
            "evidence_refs": [metric_id], "impact": impact}
