"""Worker-facing preparation with injected execution-record persistence.

The worker owns claiming, retries, stable idempotency keys and submission.
persist_run receives a record descriptor, not a finalized backend API contract.
It must commit the record before returning its receipt. No DB or A19 writes
are performed here. The backend must independently verify all returned IDs.
"""

from copy import deepcopy
from datetime import datetime, timezone
import re

from agents.healing_service_adapter import prepare_a2_with_internal_service
from agents.diagnosis_record import prepare_diagnosis_record


def prepare_healing_job(incident_id, *, service, diagnosis_judge,
                        recovery_judge, persist_run):
    """Return an A19 candidate only after all invoked judges have saved records.

    Persistence happens after proposal preparation; a failed save never submits
    anything. Retry/reuse of model results and records belongs to the worker.
    Receipts contain incident_id, agent_name, agent_run_id, status (DB enum).
    diagnosis_record contains safe record_diagnosis kwargs for the worker to
    commit before submission. This function does not persist that diagnostic.
    """
    invocations = {}

    def tracked(name, judge):
        def call(context):
            item = {"incident_id": incident_id, "agent_name": name,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "status": "ok"}
            invocations[name] = item
            try:
                return judge(context)
            except TimeoutError:
                item["status"] = "timeout"
                raise
            except Exception:
                item["status"] = "failed"
                raise
            finally:
                item["ended_at"] = datetime.now(timezone.utc).isoformat()
        return call

    result = prepare_a2_with_internal_service(
        incident_id, service=service,
        diagnosis_judge=tracked("diagnosis", diagnosis_judge),
        recovery_judge=tracked("recovery", recovery_judge),
    )
    output = {**result, "agent_runs": [], "submission_candidate": None, "diagnosis_record": None}

    def stop(reason):
        return {**output, "decision": "defer", "reason": reason,
                "a19_body": None, "submission_candidate": None}

    for name, key in (("diagnosis", "diagnosis"), ("recovery", "proposal")):
        if name not in invocations:
            continue
        record = invocations[name]
        stage = result.get(key) or {}
        if record["status"] == "ok" and stage.get("reason") in {
            "invalid_judgment", "invalid_or_forbidden_action", "unsupported_cause",
        }:
            record["status"] = "schema_error"
        # Store validated references and decisions, never raw model responses,
        # judge input, exception messages, destination or authentication data.
        record["outcome"] = {
            field: deepcopy(stage[field]) for field in
            ("decision", "cause", "action", "policy_version", "evidence_refs")
            if field in stage
        }
        try:
            receipt = persist_run(deepcopy(record))
        except Exception:
            return stop("agent_run_save_failed")
        if (not isinstance(receipt, dict)
                or receipt.get("incident_id") != incident_id
                or receipt.get("agent_name") != name
                or receipt.get("status") != record["status"]
                or not isinstance(receipt.get("agent_run_id"), str)
                or re.fullmatch(r"ar_[0-9A-Za-z]{6,26}", receipt["agent_run_id"]) is None
                or any(saved["agent_run_id"] == receipt["agent_run_id"]
                       for saved in output["agent_runs"])):
            return stop("invalid_agent_run_receipt")
        output["agent_runs"].append({
            field: receipt[field] for field in
            ("incident_id", "agent_name", "agent_run_id", "status")
        })
        if name == "diagnosis" and record["status"] == "ok" and stage.get("decision") == "diagnosed":
            try:
                output["diagnosis_record"] = prepare_diagnosis_record(stage, output["agent_runs"][-1])
            except (TypeError, ValueError):
                return stop("invalid_diagnosis_record")

    if result["decision"] == "candidate":
        recovery = next((item for item in output["agent_runs"]
                         if item["agent_name"] == "recovery" and item["status"] == "ok"), None)
        if recovery is None or len(output["agent_runs"]) != 2 or any(
                item["status"] != "ok" for item in output["agent_runs"]):
            return stop("successful_agent_runs_required")
        output["submission_candidate"] = {
            "incident_id": incident_id,
            "agent_run_id": recovery["agent_run_id"],
            "body": deepcopy(result["a19_body"]),
        }
        # This remains a candidate: the worker must commit diagnosis_record
        # before using it for A19, and stop if diagnosis persistence fails.
    return output
