"""Validate a trusted A15/A16 handoff before sending facts to Diagnosis.

The API service supplies this snapshot after reading its own database. This
module never reads the database or promotes client-provided metrics to facts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from math import isfinite
from typing import Any


_TEN_SECOND_MEASURES = ("internal_p95_ms", "upstream_p95_ms", "queue_depth")


def _impact(data, refs):
    if data is None or isinstance(data, Mapping) and data.get("complete") is False:
        return {}
    if not isinstance(data, Mapping) or data.get("complete") is not True:
        raise ValueError("invalid impact completeness")
    if len(refs) != 3 or data.get("metric_ids") != refs:
        raise ValueError("impact evidence mismatch")
    counts = ("offered_requests", "accepted_count", "valid_completed_count",
              "rejections", "timeouts", "errors")
    if any(type(data.get(key)) is not int or data[key] < 0 for key in counts):
        raise ValueError("invalid impact counts")
    offered = data["offered_requests"]
    if offered <= 0 or any(data[key] > offered for key in counts[1:]):
        raise ValueError("invalid impact totals")
    expected = {"valid_completed_rate": data["valid_completed_count"] / offered,
                "error_rate": (data["rejections"] + data["timeouts"] + data["errors"]) / offered}
    for key, ratio in expected.items():
        value = data.get(key)
        if (type(value) not in (int, float) or not isfinite(value) or
                not 0 <= value <= 1 or abs(value - ratio) > 1e-6):
            raise ValueError("inconsistent impact rate")
    result = {key: data[key] for key in counts}
    lower = data.get("duplicate_ratio_lower_bound")
    if lower is not None:
        if type(lower) not in (int, float) or not isfinite(lower) or not 0 <= lower <= 1:
            raise ValueError("invalid duplicate ratio lower bound")
        result["duplicate_ratio_lower_bound"] = lower
        # Existing Diagnosis requires a threshold witness, not an exact ratio.
        # Below-threshold bounds cannot establish that actual duplication is low.
        if lower >= 0.5:
            result["duplicate_ratio"] = lower
    return result


def _aware_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("missing observation time")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError("invalid observation time") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("observation time needs a timezone")
    return parsed


def normalize_diagnosis_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Accept only the last completed 10-second metric in a valid 30-second window."""
    if not isinstance(snapshot, Mapping):
        raise ValueError("invalid diagnosis snapshot")
    incident_id, metric_id = snapshot.get("incident_id"), snapshot.get("metric_id")
    detection = snapshot.get("detection")
    if (not isinstance(incident_id, str) or not incident_id or
            not isinstance(metric_id, str) or not metric_id or
            not isinstance(detection, Mapping)):
        raise ValueError("missing incident or metric evidence")
    refs = detection.get("evidence_refs")
    if (not isinstance(refs, list) or not refs or
            any(not isinstance(ref, str) or not ref for ref in refs) or
            len(refs) != len(set(refs)) or refs[-1] != metric_id or
            snapshot.get("evidence_refs") != [metric_id]):
        raise ValueError("representative metric does not match A15 evidence")
    start, end = _aware_time(detection.get("from")), _aware_time(detection.get("to"))
    metric_start = _aware_time(snapshot.get("window_at"))
    if (end - start != timedelta(seconds=30) or
            metric_start != end - timedelta(seconds=10) or
            snapshot.get("phase") not in {"live", "fault"}):
        raise ValueError("metric is outside the completed detection window")
    samples, p95 = detection.get("sample_count"), detection.get("p95_ms")
    if (detection.get("sample_status") != "valid" or
            not isinstance(samples, int) or isinstance(samples, bool) or samples < 30 or
            not isinstance(p95, (int, float)) or isinstance(p95, bool) or
            not isfinite(p95) or p95 < 0 or
            snapshot.get("sample_count") != samples or snapshot.get("p95_ms") != p95 or
            snapshot.get("upstream_status") != detection.get("upstream_status")):
        raise ValueError("invalid or inconsistent 30-second observation")
    # The selected metric describes one 10-second slice. Its counts and
    # duplicate ratio cannot represent impact across the 30-second incident.
    # Leave impact unconfirmed until the API supplies a checked full-window
    # aggregate; this also prevents R1 from using a single-slice ratio.
    facts = {key: snapshot[key] for key in _TEN_SECOND_MEASURES if key in snapshot}
    facts.update(_impact(snapshot.get("impact_30s"), refs))
    baseline = snapshot.get("baseline_30s")
    if baseline is not None:
        if not isinstance(baseline, Mapping):
            raise ValueError("invalid baseline")
        before = _aware_time(baseline.get("from"))
        until = _aware_time(baseline.get("to"))
        if until != start or until - before != timedelta(seconds=30):
            raise ValueError("baseline is not immediately before detection")
        clean = {"from": before.isoformat(), "to": until.isoformat(),
                 "complete": baseline.get("complete") is True,
                 "health_status": "unverified_pre_detection_window",
                 "p95_aggregation": "max_of_10s_windows_not_raw_30s"}
        if baseline.get("complete") is True:
            baseline_refs = baseline.get("metric_ids")
            if (not isinstance(baseline_refs, list) or len(baseline_refs) != 3 or
                any(not isinstance(ref, str) or not ref for ref in baseline_refs) or
                len(set(baseline_refs)) != 3 or set(baseline_refs) & set(refs)):
                raise ValueError("invalid baseline evidence")
            clean["metric_ids"] = list(baseline_refs)
            for key in ("offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors"):
                value = baseline.get(key)
                if type(value) is not int or value < 0:
                    raise ValueError("invalid baseline count")
                clean[key] = value
            for key in ("p95_ms", "internal_p95_ms", "upstream_p95_ms", "queue_depth_max", "inflight_max", "valid_completed_rate", "error_rate"):
                value = baseline.get(key)
                if value is not None and (type(value) not in (int, float) or not isfinite(value) or value < 0):
                    raise ValueError("invalid baseline measure")
                clean[key] = value
        facts["baseline_30s"] = clean
    duration = snapshot.get("threshold_exceeded_for_s")
    if duration is not None:
        if type(duration) is not int or duration < 0 or duration != detection.get("threshold_exceeded_for_s"):
            raise ValueError("invalid detection duration")
        facts["threshold_exceeded_for_s"] = duration
    # The current server contract has no configured concurrency cap. Preserve
    # unknown instead of treating observed inflight maxima as server capacity.
    facts["configured_concurrency_limit"] = None
    facts["observation_scope"] = {
        "detection_window_seconds": 30,
        "representative_window_seconds": 10,
        "impact_window_seconds": 30 if "offered_requests" in facts else None,
        "internal_upstream_latency_and_queue": "representative_10s",
        "internal_latency_measurement": "w49_observed_db_work_only",
        "queue_depth_measurement": "unavailable",
        "duplicate_ratio_meaning": "lower_bound_not_exact",
    }
    return {"incident_id": incident_id, "metric_id": metric_id,
            "sample_count": samples, "p95_ms": p95,
            "upstream_status": detection.get("upstream_status"), **facts}
