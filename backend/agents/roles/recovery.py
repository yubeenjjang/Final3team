"""Structured recovery proposal; execution remains with the policy service."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any


Judge = Callable[[dict[str, Any]], Mapping[str, Any]]


def propose_route_recovery(diagnosis: Mapping[str, Any], policy: Mapping[str, Any],
                           judge: Judge) -> dict[str, Any]:
    incident_id = diagnosis.get("incident_id")
    refs = diagnosis.get("evidence_refs")
    version = policy.get("policy_version")
    base = {"incident_id": incident_id, "decision": "defer", "action": None,
            "policy_version": version, "evidence_refs": refs}
    if (not isinstance(incident_id, str) or not incident_id or
        diagnosis.get("decision") != "diagnosed" or
        not isinstance(refs, list) or not refs or
        not isinstance(version, str) or not version):
        return {**base, "reason": "invalid_handoff"}
    if diagnosis.get("cause") == "uncertain":
        return {**base, "reason": "cause_uncertain"}
    if not isinstance(diagnosis.get("cause"), str) or diagnosis.get("cause") not in {"duplicate_work", "capacity", "route_upstream", "crowd_upstream"}:
        return {**base, "reason": "invalid_handoff"}
    allowed = policy.get("allowed")
    if not isinstance(allowed, list) or not all(isinstance(x, str) for x in allowed):
        return {**base, "reason": "invalid_policy"}
    not_allowed = policy.get("not_allowed", [])
    if (not isinstance(not_allowed, list) or
        any(not isinstance(item, Mapping) or
            not isinstance(item.get("action"), str) or
            not isinstance(item.get("reason"), str)
            for item in not_allowed)):
        return {**base, "reason": "invalid_policy"}
    base["rejected_actions"] = [
        {"action": item["action"], "reason": item["reason"]}
        for item in not_allowed]
    attempts = policy.get("remaining_attempts")
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts <= 0:
        return {**base, "reason": "budget_exhausted"}
    try:
        result = judge({"incident_id": incident_id, "cause": diagnosis.get("cause"),
                        "facts": diagnosis.get("facts", {}), "evidence_refs": refs,
                        "policy_version": version, "allowed": allowed,
                        "not_allowed": base["rejected_actions"]})
    except Exception:
        return {**base, "reason": "judge_unavailable"}
    if not isinstance(result, Mapping):
        return {**base, "reason": "invalid_judgment"}
    action = result.get("action")
    if (result.get("decision") == "defer" and action is None and
        result.get("evidence_refs") == refs):
        return {**base, "reason": str(result.get("reason", ""))[:300] or "model_deferred"}
    if (result.get("decision") != "select" or action not in allowed or
        result.get("evidence_refs") != refs):
        return {**base, "reason": "invalid_or_forbidden_action"}
    # Baseline _flights is not a new recovery action.
    facts = diagnosis.get("facts", {})
    if action == "singleflight_enable" and (
        diagnosis.get("cause") != "duplicate_work" or
        not isinstance(facts, Mapping) or
        not isinstance(facts.get("duplicate_ratio"), (int, float)) or
        facts["duplicate_ratio"] < 0.5 or
        policy.get("independent_singleflight_toggle") is not True
    ):
        return {**base, "reason": "singleflight_prerequisite_missing",
                "rejected_actions": [
                    *base["rejected_actions"],
                    {"action": action, "reason": "singleflight_prerequisite_missing"}]}
    return {**base, "decision": "select", "action": action,
            "reason": str(result.get("reason", ""))[:300],
            "stop_condition": str(result.get("stop_condition", ""))[:300]}
