"""Deterministic B1 decision. A19 remains the final policy gate."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agents.a19_plan import build_a19_select_payload
from agents.healing_input import normalize_diagnosis_snapshot
from agents.healing_contract import normalize_a18_policy


def prepare_b1_candidate(snapshot: Mapping[str, Any], initial_a18: Mapping[str, Any],
                         current_a18: Mapping[str, Any]) -> dict[str, Any]:
    """Select R2 only from checked W48 evidence and unchanged A18 policy."""
    try:
        facts = normalize_diagnosis_snapshot(snapshot)
        incident_id = facts["incident_id"]
        first = normalize_a18_policy(initial_a18, incident_id=incident_id)
        current = normalize_a18_policy(current_a18, incident_id=incident_id)
        if first != current or "bounded_queue_adjust" not in current["allowed"]:
            return {"decision": "defer", "reason": "policy_rejected", "a19_body": None}
        if (facts.get("upstream_status") != "normal" or
                facts.get("threshold_exceeded_for_s", 0) < 30 or
                facts.get("internal_p95_ms") is None or
                facts["internal_p95_ms"] <= 3000 or
                facts.get("offered_requests", 0) < 30):
            return {"decision": "defer", "reason": "insufficient_diagnosis", "a19_body": None}
        diagnosis = {"incident_id": incident_id, "decision": "diagnosed", "cause": "capacity",
                     "evidence_refs": [facts["metric_id"]]}
        proposal = {"incident_id": incident_id, "decision": "select",
                    "action": "bounded_queue_adjust", "policy_version": current["policy_version"],
                    "evidence_refs": diagnosis["evidence_refs"],
                    "reason": "W48 내부 지연과 유효 표본에 따른 B1 R2 조치"}
        body = build_a19_select_payload(diagnosis, current_a18, proposal)
    except (KeyError, TypeError, ValueError):
        return {"decision": "defer", "reason": "insufficient_sample", "a19_body": None}
    return {"decision": "candidate", "reason": "rule_selected", "a19_body": body}
