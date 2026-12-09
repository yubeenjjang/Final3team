"""Read-only structured diagnosis for route overload incidents."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any


Judge = Callable[[dict[str, Any]], Mapping[str, Any]]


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
    allowed = ("duplicate_ratio", "internal_p95_ms", "upstream_p95_ms",
               "queue_depth", "upstream_status", "sample_count")
    facts = {key: incident[key] for key in allowed if key in incident}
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
    return {"incident_id": incident_id, "decision": "diagnosed", "cause": cause,
            "reason": str(result.get("reason", ""))[:300], "facts": facts,
            "evidence_refs": [metric_id]}
