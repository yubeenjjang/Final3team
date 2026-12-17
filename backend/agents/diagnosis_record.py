"""Prepare narrow record_diagnosis arguments; never store model prose or write DB."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from math import isfinite
import re

from agents.roles.diagnosis import summarize_route_impact


_COUNTS = {"sample_count", "threshold_exceeded_for_s", "offered_requests",
           "valid_completed_count", "rejections", "timeouts"}
_MEASURES = {"detection_p95_ms_30s", "internal_p95_ms", "upstream_p95_ms", "queue_depth",
             "configured_concurrency_limit", "duplicate_ratio", "duplicate_ratio_lower_bound"}
_BASE_COUNTS = {"offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors"}
_BASE_MEASURES = {"p95_ms", "internal_p95_ms", "upstream_p95_ms", "queue_depth_max",
                  "inflight_max", "valid_completed_rate", "error_rate"}
_SCOPE = {"detection_window_seconds": 30, "representative_window_seconds": 10,
          "internal_upstream_latency_and_queue": "representative_10s",
          "internal_latency_measurement": "w49_observed_db_work_only",
          "queue_depth_measurement": "unavailable", "duplicate_ratio_meaning": "lower_bound_not_exact"}


def _number(value, *, count=False, ratio=False):
    if value is None and not count:
        return None
    if (type(value) not in ((int,) if count else (int, float)) or not isfinite(value)
            or value < 0 or ratio and value > 1):
        raise ValueError("invalid diagnosis observation")
    return value


def _refs(value):
    if (not isinstance(value, list) or not value
            or any(not isinstance(ref, str) or re.fullmatch(r"rqm_[0-9]+", ref) is None for ref in value)
            or len(value) != len(set(value))):
        raise ValueError("invalid diagnosis evidence")
    return list(value)


def _baseline(value):
    if not isinstance(value, Mapping):
        raise ValueError("invalid diagnosis baseline")
    # Support numeric-only baseline facts produced by diagnose_route_overload._baseline_facts()
    # without fabricating absent from/to/metric_ids/complete fields.
    if not any(key in value for key in ("complete", "from", "to", "metric_ids")):
        clean = {
            "health_status": "unverified_pre_detection_window",
            "p95_aggregation": "max_of_10s_windows_not_raw_30s",
        }
        for key in sorted(_BASE_COUNTS | _BASE_MEASURES):
            if key in value:
                clean[key] = _number(value[key], count=key in _BASE_COUNTS,
                                     ratio=key in {"valid_completed_rate", "error_rate"})
        if not clean.get("offered_requests") or "p95_ms" not in clean:
            raise ValueError("invalid diagnosis baseline")
        return clean
    if type(value.get("complete")) is not bool:
        raise ValueError("invalid diagnosis baseline")
    try:
        start, end = (datetime.fromisoformat(value[key]) for key in ("from", "to"))
        valid = start.utcoffset() is not None and end.utcoffset() is not None and end - start == timedelta(seconds=30)
    except (KeyError, TypeError, ValueError):
        raise ValueError("invalid diagnosis baseline time") from None
    if not valid:
        raise ValueError("invalid diagnosis baseline time")
    clean = {"from": start.isoformat(), "to": end.isoformat(), "complete": value["complete"],
             "health_status": "unverified_pre_detection_window",
             "p95_aggregation": "max_of_10s_windows_not_raw_30s"}
    if value["complete"]:
        clean["metric_ids"] = _refs(value.get("metric_ids"))
        if len(clean["metric_ids"]) != 3:
            raise ValueError("invalid baseline evidence count")
        for key in sorted(_BASE_COUNTS | _BASE_MEASURES):
            if key in value:
                clean[key] = _number(value[key], count=key in _BASE_COUNTS,
                                     ratio=key in {"valid_completed_rate", "error_rate"})
    return clean


def prepare_diagnosis_record(diagnosis, receipt):
    """Return kwargs for the worker's record_diagnosis call after run persistence.

    receipt must come from the trusted backend. Checking its shape here does
    not establish DB existence; record_diagnosis must verify it independently.
    Cause remains a hypothesis. No free-form model reason is copied.
    """
    if not isinstance(diagnosis, Mapping) or not isinstance(receipt, Mapping):
        raise ValueError("missing diagnosis or saved run")
    iid = diagnosis.get("incident_id")
    cause = diagnosis.get("cause")
    if (not isinstance(iid, str) or not iid or diagnosis.get("decision") != "diagnosed"
            or not isinstance(cause, str) or cause not in {"capacity", "duplicate_work", "route_upstream", "uncertain"}
            or receipt.get("incident_id") != iid or receipt.get("agent_name") != "diagnosis"
            or receipt.get("status") != "ok" or not isinstance(receipt.get("agent_run_id"), str)
            or re.fullmatch(r"ar_[0-9A-Za-z]{6,26}", receipt["agent_run_id"]) is None):
        raise ValueError("invalid diagnosis run binding")
    refs = _refs(diagnosis.get("evidence_refs"))
    facts = diagnosis.get("facts")
    if not isinstance(facts, Mapping):
        raise ValueError("missing diagnosis observations")
    clean = {}
    for key in sorted(_COUNTS | _MEASURES):
        if key in facts:
            clean[key] = _number(facts[key], count=key in _COUNTS, ratio=key.startswith("duplicate_ratio"))
    if type(clean.get("sample_count")) is not int or clean["sample_count"] < 30:
        raise ValueError("insufficient diagnosis sample")
    if "upstream_status" in facts:
        if not isinstance(facts["upstream_status"], str) or facts["upstream_status"] not in {"normal", "degraded", "unknown"}:
            raise ValueError("invalid upstream status")
        clean["upstream_status"] = facts["upstream_status"]
    if "baseline_30s" in facts:
        clean["baseline_30s"] = _baseline(facts["baseline_30s"])
        if set(clean["baseline_30s"].get("metric_ids", [])) & set(refs):
            raise ValueError("baseline overlaps diagnosis evidence")
    if "observation_scope" in facts:
        expected = {**_SCOPE, "impact_window_seconds": 30 if "offered_requests" in clean else None}
        if facts["observation_scope"] != expected:
            raise ValueError("invalid observation scope")
        clean["observation_scope"] = expected
    unknowns = []
    if cause == "uncertain":
        unknowns.append("cause_uncertain")
    if clean.get("queue_depth") is None:
        unknowns.append("queue_depth_unavailable")
    if clean.get("configured_concurrency_limit") is None:
        unknowns.append("configured_concurrency_limit_unavailable")
    if "baseline_30s" in clean:
        unknowns.append("baseline_health_unverified")
    else:
        unknowns.append("baseline_unavailable")
    if clean.get("upstream_status", "unknown") == "unknown":
        unknowns.append("upstream_status_unconfirmed")
    return {"incident_id": iid, "agent_run_id": receipt["agent_run_id"],
            "verified_facts": {"observations": clean, "impact": summarize_route_impact(clean)},
            "hypotheses": [] if cause == "uncertain" else [{"cause": cause, "evidence_refs": list(refs)}],
            "unknowns": unknowns, "evidence_refs": refs, "affected_features": []}
