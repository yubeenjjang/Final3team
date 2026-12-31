"""Recheck report claims from preserved evidence; no DB/network/model calls."""

from datetime import datetime
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
F1 = "Docs/Step 5/evidence/w70/runs/r6_aws_34b0b313/f1_cross.json"
M1 = "Docs/Step 4/evidence/auto-healing/w51/b1/runs/a1_pilot_unique_keys_4801."
INCIDENT = "inc_01MA3FHPZ293PNFK2JXYEE1J0N"


def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def elapsed(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def main():
    source = read(F1)
    complete = source["완주"]
    f1_events = {event["note"]: event["at"] for event in complete["latency_events"]}
    assert complete["걸린 초"] == 21
    assert complete.get("incident_id") is None
    assert "trial_id" not in complete and "started_at" not in complete
    assert elapsed(f1_events["detected"], f1_events["validated"]) == 8.000555
    assert complete["series"][-2]["db_p95_ms"] > 500
    assert complete["series"][-2]["p95_ms"] < 60
    assert complete["series"][-1]["db_p95_ms"] < 10
    assert [e["note"] for e in complete["latency_events"]] == [
        "detected", "diagnosis_recorded", "reserved", "applied", "validated",
    ]

    events = [event for event in read(M1 + "incident_events.json")
              if event["incident_id"] == INCIDENT]
    plan, = [plan for plan in read(M1 + "recovery_plans.json") if plan["incident_id"] == INCIDENT]
    attempt, = [a for a in read(M1 + "recovery_attempts.json") if a["incident_id"] == INCIDENT]
    outcome, = [o for o in read(M1 + "incident_outcomes.json") if o["incident_id"] == INCIDENT]
    assert plan["plan_id"] == attempt["plan_id"]
    assert plan["action"] == attempt["action"] == "bounded_queue_adjust"
    assert plan["policy_verdict"] == "allowed" and plan["decided_by"] == "recovery_agent"
    assert [e["note"] for e in events] == [
        "detected", "diagnosis_recorded", "reserved", "claimed", "applied", "disabled", "validated", "closed",
    ]
    assert attempt["validation_result"] == "no_effect" and attempt["stop_reason"] == "time_limit"
    assert outcome["final_mode"] == "unresolved" and outcome["mttr_s"] is None
    assert attempt["after_metrics"]["sustained_healthy_s"] == 0
    assert (attempt["after_metrics"]["valid_completed_count"]
            + attempt["after_metrics"]["r2_shed_count"] == attempt["after_metrics"]["offered_requests"])

    paths = [F1] + [M1 + name + ".json" for name in (
        "incident_events", "recovery_plans", "recovery_attempts", "incident_outcomes",
    )]
    result = {
        "scope": "Preserved evidence only; no new execution or inferred missing timestamps/IDs",
        "hash_normalization": "UTF-8 with LF newlines",
        "source_sha256": {p: hashlib.sha256((ROOT / p).read_text(encoding="utf-8").encode()).hexdigest() for p in paths},
        "f1": {
            "record_key": F1 + "#/완주",
            "reported_completion_seconds": complete["걸린 초"],
            "trial_id": None, "absolute_trial_start": None, "client_observed_end": None,
            "missing_metadata_status": "QA confirmed not preserved: exact start/end and trial_id",
            "measurement_basis": {
                "source": "QA handoff after inspecting f1_cross.py; not independently re-run",
                "clock": "QA computer",
                "start": "Immediately after trial start request returned HTTP 202",
                "end": "Completed first observed by status polling",
                "poll_interval_seconds": 1,
                "rounding": "Rounded to whole seconds",
                "includes": ["Preparation before fault injection", "Polling interval"],
            },
            "qa_file_start": source["시작"],
            "injected_at": complete["injected_at"],
            "events": f1_events, "released_at": complete["released_at"],
            "detection_to_validation_seconds": elapsed(f1_events["detected"], f1_events["validated"]),
            "injection_to_release_seconds": elapsed(complete["injected_at"], complete["released_at"]),
            "first_sample_to_release_seconds": elapsed(complete["series"][0]["at"], complete["released_at"]),
            "series": [{k: row[k] for k in ("at", "phase", "p95_ms", "db_p95_ms")} for row in complete["series"]],
        },
        "m1_first_incident": {
            "incident_id": INCIDENT, "plan_id": plan["plan_id"], "attempt_id": attempt["attempt_id"],
            "agent_run_id": plan["agent_run_id"], "policy_verdict": plan["policy_verdict"],
            "policy_version": plan["policy_version"], "plan_created_at": plan["created_at"],
            "events": [{k: event[k] for k in ("occurred_at", "note", "ref_id", "to_status")} for event in events],
            "after_metrics": attempt["after_metrics"], "validation_result": attempt["validation_result"],
            "stop_reason": attempt["stop_reason"], "final_mode": outcome["final_mode"], "mttr_s": outcome["mttr_s"],
        },
    }
    target = Path(__file__).with_name("feedback2_evidence_summary.json")
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("F1: 21s reported; detection-to-validation 8.000555s; missing start/ID left null")
    print("M1: incident/plan/attempt join valid; 8 events; unresolved with null MTTR")
    print(f"Wrote {target.name}")


if __name__ == "__main__":
    main()
