"""Validate A18 policy data before passing it to the Recovery judge.

The A18 API is not yet wired to the Agent. This pure adapter does not submit
plans or execute actions, and an A19 policy gate must recheck every proposal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


_ACTIONS = {"singleflight_enable", "bounded_queue_adjust", "valid_cache_serve",
            "fallback_provider_switch", "safe_degrade", "rollback"}


def normalize_a18_policy(data: Mapping[str, Any], *, incident_id: str,
                         independent_singleflight_toggle: bool = False) -> dict[str, Any]:
    """Return a narrow, non-executable Recovery input or raise ValueError."""
    if not isinstance(data, Mapping) or data.get("incident_id") != incident_id:
        raise ValueError("A18 incident mismatch")
    version = data.get("policy_version")
    allowed = data.get("allowed")
    limits = data.get("limits")
    active = data.get("active_actions")
    if (not isinstance(version, str) or not version or
        not isinstance(allowed, list) or not isinstance(limits, Mapping) or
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
        if not isinstance(item, Mapping) or item.get("action") not in _ACTIONS:
            raise ValueError("invalid A18 allowed action")
        if item["action"] in names:
            raise ValueError("duplicate A18 allowed action")
        names.append(item["action"])
    if not all(isinstance(item, Mapping) and item.get("action") in _ACTIONS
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
            "remaining_attempts": remaining,
            "independent_singleflight_toggle": independent_singleflight_toggle is True}
