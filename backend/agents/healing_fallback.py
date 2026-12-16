"""Bounded handoff from failed model judgment to caller-owned B1 rules.

B1's deterministic action rules belong to the policy owner. This module only
decides whether a single rule handoff is permitted and reuses the same Agent
validation path; it never submits A19 or executes a recovery action.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from agents.healing_contract import normalize_a18_policy
from agents.healing_flow import prepare_route_recovery_candidate


_MODEL_FAILURES = frozenset({
    "judge_unavailable", "invalid_judgment", "invalid_or_forbidden_action",
    "unsupported_cause",
})


def prepare_recovery_with_b1_fallback(
    incident: Mapping[str, Any],
    a18_snapshot: Mapping[str, Any],
    current_a18: Mapping[str, Any],
    diagnosis_judge: Callable,
    recovery_judge: Callable,
    b1_diagnosis_judge: Callable,
    b1_recovery_judge: Callable,
    *,
    w48_allows_b1: bool,
    seconds_remaining: float,
    independent_singleflight_toggle: bool = False,
) -> dict[str, Any]:
    """Try B1 once after a model failure, only under unchanged valid policy."""
    model_result = prepare_route_recovery_candidate(
        incident, a18_snapshot, current_a18, diagnosis_judge, recovery_judge,
        independent_singleflight_toggle=independent_singleflight_toggle,
    )
    if model_result["decision"] == "candidate":
        return {**model_result, "decision_source": "agent", "fallback_reason": None}

    reason = model_result["reason"]
    if (reason not in _MODEL_FAILURES or w48_allows_b1 is not True
            or isinstance(seconds_remaining, bool)
            or not isinstance(seconds_remaining, (int, float))
            or not 0 < seconds_remaining <= 300):
        return {**model_result, "decision_source": "none", "fallback_reason": None}

    incident_id = incident.get("incident_id")
    try:
        first = normalize_a18_policy(
            a18_snapshot, incident_id=incident_id,
            independent_singleflight_toggle=independent_singleflight_toggle,
        )
        current = normalize_a18_policy(
            current_a18, incident_id=incident_id,
            independent_singleflight_toggle=independent_singleflight_toggle,
        )
    except ValueError:
        return {**model_result, "decision_source": "none", "fallback_reason": None}
    if first != current or current["remaining_attempts"] <= 0 or not current["allowed"]:
        return {**model_result, "decision_source": "none", "fallback_reason": None}

    rule_result = prepare_route_recovery_candidate(
        incident, current_a18, current_a18,
        b1_diagnosis_judge, b1_recovery_judge,
        independent_singleflight_toggle=independent_singleflight_toggle,
    )
    if rule_result["decision"] != "candidate":
        return {**rule_result, "decision_source": "none", "fallback_reason": reason}
    return {**rule_result, "decision_source": "rule", "fallback_reason": reason}
