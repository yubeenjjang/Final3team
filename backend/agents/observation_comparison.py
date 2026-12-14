"""Describe probe baseline/fault changes without granting recovery authority."""

from collections.abc import Mapping
from math import isfinite

from agents.healing_input import _impact


def compare_probe_observations(baseline, fault):
    """Each phase supplies windows and impact_30s from the same probe run.

    Window p95 maxima are labeled explicitly; they are not raw 30-second p95.
    This result is analysis data, never a trusted incident or recovery input.
    """
    phases = []
    run_ids = set()
    for phase, data in (("baseline", baseline), ("fault", fault)):
        if not isinstance(data, Mapping) or not isinstance(data.get("windows"), list):
            raise ValueError("invalid phase")
        rows = data["windows"]
        if len(rows) != 3 or any(not isinstance(row, Mapping) or row.get("phase") != phase for row in rows):
            raise ValueError("three phase windows required")
        ids = [row.get("metric_id") for row in rows]
        for row in rows:
            run_id = row.get("simulation_id")
            if not isinstance(run_id, str) or not run_id:
                raise ValueError("missing probe run")
            run_ids.add(run_id)
        if any(not isinstance(ref, str) or not ref for ref in ids) or len(set(ids)) != 3:
            raise ValueError("invalid probe evidence")
        impact = data.get("impact_30s")
        if not isinstance(impact, Mapping) or impact.get("complete") is not True:
            raise ValueError("complete impact required")
        _impact(impact, ids)
        for key in ("offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors"):
            if any(type(row.get(key)) is not int or row[key] < 0 for row in rows):
                raise ValueError("invalid window counts")
            if sum(row[key] for row in rows) != impact[key]:
                raise ValueError("aggregate mismatch")
        values = {}
        for key in ("p95_ms", "internal_p95_ms", "upstream_p95_ms"):
            if any(key not in row or row[key] is not None and (
                type(row[key]) not in (int, float) or not isfinite(row[key]) or row[key] < 0
            ) for row in rows):
                raise ValueError("invalid latency")
            measured = [row[key] for row in rows if row[key] is not None]
            values[key] = max(measured) if measured else None
        phases.append({"metric_ids": ids, "max_of_10s_p95_ms": values,
                       "valid_completed_rate": impact["valid_completed_rate"],
                       "error_rate": impact["error_rate"],
                       "counts": {key: impact[key] for key in (
                           "offered_requests", "accepted_count", "valid_completed_count",
                           "rejections", "timeouts", "errors")},
                       "latency_population": "probe_valid_completions_only",
                       "latency_measured_windows": {key: sum(row[key] is not None for row in rows)
                                                    for key in values}})
    if len(run_ids) != 1:
        raise ValueError("probe runs differ")
    return {"source": "w106_probe", "simulation_id": next(iter(run_ids)), "recovery_authorized": False,
            "internal_latency_is_estimate": True,
            "baseline": phases[0], "fault": phases[1],
            "latency_delta_ms": {key: (phases[1]["max_of_10s_p95_ms"][key] - phases[0]["max_of_10s_p95_ms"][key]
                                      if phases[1]["latency_measured_windows"][key] == 3
                                      and phases[0]["latency_measured_windows"][key] == 3 else None)
                                 for key in phases[0]["max_of_10s_p95_ms"]},
            "valid_completed_rate_delta": phases[1]["valid_completed_rate"] - phases[0]["valid_completed_rate"],
            "error_rate_delta": phases[1]["error_rate"] - phases[0]["error_rate"]}
