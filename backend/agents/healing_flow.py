"""Prepare a route recovery candidate without submitting or executing A19."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from agents.a19_plan import build_a19_select_payload
from agents.healing_contract import propose_from_a18
from agents.healing_input import normalize_diagnosis_snapshot
from agents.roles.diagnosis import diagnose_route_overload


def prepare_route_recovery_candidate(
    incident: Mapping[str, Any],
    a18_snapshot: Mapping[str, Any],
    current_a18: Mapping[str, Any],
    diagnosis_judge: Callable,
    recovery_judge: Callable,
    *,
    independent_singleflight_toggle: bool = False,
) -> dict[str, Any]:
    """Fail closed across Diagnosis, Recovery and a caller-supplied A18 recheck.

    The caller must obtain current_a18 separately immediately before this call.
    A19 still has to enforce its own policy gate when the body is submitted.
    """
    diagnosis = diagnose_route_overload(incident, diagnosis_judge)
    if diagnosis["decision"] != "diagnosed":
        return {"decision": "defer", "reason": diagnosis["reason"],
                "diagnosis": diagnosis, "proposal": None, "a19_body": None}

    try:
        proposal = propose_from_a18(
            diagnosis, a18_snapshot, recovery_judge,
            independent_singleflight_toggle=independent_singleflight_toggle,
        )
    except ValueError:
        return {"decision": "defer", "reason": "invalid_a18",
                "diagnosis": diagnosis, "proposal": None, "a19_body": None}
    if proposal["decision"] != "select":
        return {"decision": "defer", "reason": proposal["reason"],
                "diagnosis": diagnosis, "proposal": proposal, "a19_body": None}

    try:
        body = build_a19_select_payload(
            diagnosis, current_a18, proposal,
            independent_singleflight_toggle=independent_singleflight_toggle,
        )
    except ValueError:
        return {"decision": "defer", "reason": "a18_recheck_rejected",
                "diagnosis": diagnosis, "proposal": proposal, "a19_body": None}
    return {"decision": "candidate", "reason": "validated_for_submission",
            "diagnosis": diagnosis, "proposal": proposal, "a19_body": body}


def prepare_route_recovery_from_snapshot(
    snapshot: Mapping[str, Any],
    a18_snapshot: Mapping[str, Any],
    current_a18: Mapping[str, Any],
    diagnosis_judge: Callable,
    recovery_judge: Callable,
    *,
    independent_singleflight_toggle: bool = False,
) -> dict[str, Any]:
    """Start the existing proposal flow only after trusted A15/A16 alignment."""
    try:
        incident = normalize_diagnosis_snapshot(snapshot)
    except ValueError:
        return {"decision": "defer", "reason": "invalid_observation",
                "diagnosis": None, "proposal": None, "a19_body": None}
    return prepare_route_recovery_candidate(
        incident, a18_snapshot, current_a18, diagnosis_judge, recovery_judge,
        independent_singleflight_toggle=independent_singleflight_toggle,
    )
