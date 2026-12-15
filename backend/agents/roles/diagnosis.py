"""Read-only structured diagnosis for route overload incidents."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from math import isfinite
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
        if type(observed := value.get(key)) in (int, float) and isfinite(observed) and observed >= 0
    }
    if not metrics.get("offered_requests") or "p95_ms" not in metrics:
        return None
    return metrics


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
    allowed = ("duplicate_ratio", "p95_ms", "internal_p95_ms", "upstream_p95_ms",
               "queue_depth", "inflight_max", "upstream_status", "sample_count")
    facts = {key: incident[key] for key in allowed if key in incident}
    baseline = _baseline_facts(incident.get("baseline_30s"))
    if baseline is not None:
        facts["baseline_30s"] = baseline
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
    if cause not in {"duplicate_work", "capacity", "route_upstream", "uncertain"} or (
        not isinstance(refs, list) or metric_id not in refs or
        any(ref != metric_id for ref in refs)
    ):
        return {"incident_id": incident_id, "decision": "defer",
                "reason": "invalid_judgment", "evidence_refs": [metric_id]}
    return {"incident_id": incident_id, "decision": "diagnosed", "cause": cause,
            "reason": str(result.get("reason", ""))[:300], "facts": facts,
            "evidence_refs": [metric_id]}
