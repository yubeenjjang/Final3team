"""Validate A18 policy data before passing it to the Recovery judge.

The A18 API is not yet wired to the Agent. This pure adapter does not submit
plans or execute actions, and an A19 policy gate must recheck every proposal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agents.roles.recovery import propose_route_recovery


_ACTIONS = {"singleflight_enable", "bounded_queue_adjust", "valid_cache_serve",
            "fallback_provider_switch", "safe_degrade", "rollback", "bounded_retry", "circuit_breaker"}


def normalize_a18_policy(data: Mapping[str, Any], *, incident_id: str,
                         independent_singleflight_toggle: bool = False) -> dict[str, Any]:
    """Return a narrow, non-executable Recovery input or raise ValueError."""
    if not isinstance(data, Mapping) or data.get("incident_id") != incident_id:
        raise ValueError("A18 incident mismatch")
    version = data.get("policy_version")
    allowed = data.get("allowed")
    not_allowed = data.get("not_allowed", [])
    limits = data.get("limits")
    active = data.get("active_actions")
    if (not isinstance(version, str) or not version or
        not isinstance(allowed, list) or not isinstance(not_allowed, list) or
        not isinstance(limits, Mapping) or
        not isinstance(active, list)):
        raise ValueError("invalid A18 policy shape")
    max_attempts = limits.get("max_attempts_per_incident")
    attempts_used = limits.get("attempts_used")
    max_active = limits.get("max_active_actions")
    if (any(not isinstance(value, int) or isinstance(value, bool) for value in
            (max_attempts, attempts_used, max_active)) or
        max_attempts < 0 or attempts_used < 0 or attempts_used > max_attempts or
        max_active < 1):
        raise ValueError("invalid A18 limits")
    names = []
    for item in allowed:
        if (not isinstance(item, Mapping) or
            not isinstance(item.get("action"), str) or
            item["action"] not in _ACTIONS):
            raise ValueError("invalid A18 allowed action")
        preconditions = item.get("preconditions")
        if preconditions is not None and (
            not isinstance(preconditions, Mapping) or
            any(not isinstance(value, bool) for value in preconditions.values()) or
            not all(preconditions.values())
        ):
            raise ValueError("unmet or invalid A18 action precondition")
        if item["action"] in names:
            raise ValueError("duplicate A18 allowed action")
        names.append(item["action"])
    denied = []
    for item in not_allowed:
        if (not isinstance(item, Mapping) or
            not isinstance(item.get("action"), str) or
            item["action"] not in _ACTIONS or
            not isinstance(item.get("reason"), str) or not item["reason"].strip() or
            len(item["reason"]) > 300 or
            item["action"] in names or
            any(previous["action"] == item["action"] for previous in denied)):
            raise ValueError("invalid A18 not_allowed action")
        denied.append({"action": item["action"], "reason": item["reason"]})
    if not all(isinstance(item, Mapping) and
               isinstance(item.get("action"), str) and
               item["action"] in _ACTIONS
               for item in active):
        raise ValueError("invalid A18 active action")
    # A18 does not currently prove that R1 is a new toggle rather than baseline
    # _flights. An explicit trusted capability is required to propose it.
    if independent_singleflight_toggle is not True:
        names = [name for name in names if name != "singleflight_enable"]
    remaining = max_attempts - attempts_used
    if len(active) >= max_active:
        remaining = 0
    return {"policy_version": version, "allowed": names,
            "not_allowed": denied,
            "remaining_attempts": remaining,
            "independent_singleflight_toggle": independent_singleflight_toggle is True}


def propose_from_a18(diagnosis: Mapping[str, Any], a18: Mapping[str, Any],
                     judge, *, independent_singleflight_toggle: bool = False) -> dict[str, Any]:
    """Pass a validated A18 snapshot to Recovery; never execute its proposal."""
    incident_id = diagnosis.get("incident_id")
    if not isinstance(incident_id, str) or not incident_id:
        raise ValueError("diagnosis incident_id is required")
    policy = normalize_a18_policy(
        a18, incident_id=incident_id,
        independent_singleflight_toggle=independent_singleflight_toggle,
    )
    return propose_route_recovery(diagnosis, policy, judge)
