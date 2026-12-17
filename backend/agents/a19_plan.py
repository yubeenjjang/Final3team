"""Build a non-executable A19 proposal from checked Agent handoffs.

The caller must obtain A18 again and let the service policy gate verify the
incident, evidence, permissions, and budgets immediately before submission.
This module never submits a plan or executes a recovery action.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agents.healing_contract import normalize_a18_policy


def build_a19_select_payload(
    diagnosis: Mapping[str, Any],
    a18: Mapping[str, Any],
    proposal: Mapping[str, Any],
    *,
    independent_singleflight_toggle: bool = False,
) -> dict[str, Any]:
    """Validate a selected action and return only A19's request body.

    The model's free-form stop_condition is deliberately omitted: A19 applies
    its policy-controlled five-minute and rollback defaults.
    """
    incident_id = diagnosis.get("incident_id")
    if (not isinstance(incident_id, str) or not incident_id or
        diagnosis.get("decision") != "diagnosed" or
        not isinstance(diagnosis.get("cause"), str) or
        diagnosis.get("cause") not in
        {"duplicate_work", "capacity", "route_upstream", "crowd_upstream"}):
        raise ValueError("invalid diagnosis for A19")
    evidence_refs = diagnosis.get("evidence_refs")
    if (not isinstance(evidence_refs, list) or not evidence_refs or
        any(not isinstance(ref, str) or not ref for ref in evidence_refs)):
        raise ValueError("missing diagnosis evidence")

    policy = normalize_a18_policy(
        a18, incident_id=incident_id,
        independent_singleflight_toggle=independent_singleflight_toggle,
    )
    action = proposal.get("action")
    reason = proposal.get("reason")
    if (proposal.get("incident_id") != incident_id or
        proposal.get("policy_version") != policy["policy_version"] or
        proposal.get("evidence_refs") != evidence_refs or
        proposal.get("decision") != "select" or
        action not in policy["allowed"] or action == "rollback" or
        policy["remaining_attempts"] <= 0 or
        not isinstance(reason, str) or not reason.strip() or len(reason) > 300):
        raise ValueError("unsafe or stale A19 proposal")

    rejected = proposal.get("rejected_actions", [])
    if not isinstance(rejected, list):
        raise ValueError("invalid rejected actions")
    known_actions = set(policy["allowed"]) | {
        item["action"] for item in policy["not_allowed"]}
    rejected_names = set()
    for item in rejected:
        if (not isinstance(item, Mapping) or
            not isinstance(item.get("action"), str) or
            not isinstance(item.get("reason"), str) or
            not item["reason"].strip() or len(item["reason"]) > 300 or
            item["action"] == action or
            item["action"] not in known_actions or
            item["action"] in rejected_names):
            raise ValueError("invalid rejected action")
        rejected_names.add(item["action"])

    return {
        "decision": "select",
        "action": action,
        "reasons": [reason],
        "rejected_actions": [
            {"action": item["action"], "reason": item["reason"]}
            for item in rejected],
        "evidence_refs": list(evidence_refs),
    }
