"""Probe comparisons preserve provenance without authorizing recovery."""

from copy import deepcopy

import pytest

from agents.observation_comparison import compare_probe_observations


def phase(name, internal, upstream):
    rows = [{"simulation_id": "sim_fixture", "metric_id": f"{name}-{i}", "phase": name,
             "offered_requests": 10, "accepted_count": 10, "valid_completed_count": 10,
             "rejections": 0, "timeouts": 0, "errors": 0,
             "p95_ms": internal + upstream, "internal_p95_ms": internal,
             "upstream_p95_ms": upstream} for i in range(3)]
    return {"windows": rows, "impact_30s": {
        "complete": True, "metric_ids": [row["metric_id"] for row in rows],
        "offered_requests": 30, "accepted_count": 30, "valid_completed_count": 30,
        "rejections": 0, "timeouts": 0, "errors": 0,
        "valid_completed_rate": 1.0, "error_rate": 0.0,
        "duplicate_ratio_lower_bound": 0.0}}


@pytest.mark.parametrize("internal,upstream,expected", [(2006, 55, (2000, 0)), (6, 2055, (0, 2000))])
def test_latency_changes_remain_probe_analysis(internal, upstream, expected):
    result = compare_probe_observations(phase("baseline", 6, 55), phase("fault", internal, upstream))
    assert result["latency_delta_ms"]["internal_p95_ms"] == expected[0]
    assert result["latency_delta_ms"]["upstream_p95_ms"] == expected[1]
    assert result["valid_completed_rate_delta"] == 0
    assert result["source"] == "w106_probe"
    assert result["internal_latency_is_estimate"] is True
    assert result["recovery_authorized"] is False
    assert "incident_id" not in result


@pytest.mark.parametrize("case", ["different_run", "missing_window", "wrong_total", "nan", "negative", "duplicate_id"])
def test_invalid_probe_comparisons_are_rejected(case):
    fault = deepcopy(phase("fault", 2006, 55))
    if case == "different_run":
        fault["windows"][0]["simulation_id"] = "sim_other"
    elif case == "missing_window":
        fault["windows"].pop()
    elif case == "wrong_total":
        fault["windows"][0]["offered_requests"] += 1
    elif case == "nan":
        fault["windows"][0]["internal_p95_ms"] = float("nan")
    elif case == "negative":
        fault["windows"][0]["upstream_p95_ms"] = -1
    else:
        fault["windows"][0]["metric_id"] = fault["windows"][1]["metric_id"]
    with pytest.raises(ValueError):
        compare_probe_observations(phase("baseline", 6, 55), fault)


def test_unmeasured_latency_does_not_hide_total_outage():
    fault = phase("fault", 6, 55)
    for row in fault["windows"]:
        row.update(valid_completed_count=0, timeouts=10, p95_ms=None,
                   internal_p95_ms=None, upstream_p95_ms=None)
    fault["impact_30s"].update(valid_completed_count=0, timeouts=30,
                                valid_completed_rate=0.0, error_rate=1.0)
    result = compare_probe_observations(phase("baseline", 6, 55), fault)
    assert result["valid_completed_rate_delta"] == -1
    assert result["error_rate_delta"] == 1
    assert result["latency_delta_ms"]["p95_ms"] is None
    assert result["fault"]["latency_measured_windows"]["p95_ms"] == 0


def test_partial_latency_coverage_is_not_a_complete_delta():
    fault = phase("fault", 2006, 55)
    fault["windows"][0]["p95_ms"] = None
    result = compare_probe_observations(phase("baseline", 6, 55), fault)
    assert result["fault"]["latency_measured_windows"]["p95_ms"] == 2
    assert result["latency_delta_ms"]["p95_ms"] is None
