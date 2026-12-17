from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agents.healing_worker_adapter import prepare_healing_job
from test_healing_input import snapshot


def setup_job():
    policy = {"incident_id": "inc_case", "policy_version": "v1",
              "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
              "active_actions": [], "limits": {"max_active_actions": 1,
              "max_attempts_per_incident": 3, "attempts_used": 0}}
    response = Mock()
    response.model_dump.return_value = policy
    backend = Mock()
    backend.allowed_actions.return_value = response
    service = SimpleNamespace(build_diagnosis_input=Mock(return_value=snapshot()),
                              healing_service=backend)
    records = []

    def save(record):
        records.append(record)
        return {"incident_id": record["incident_id"], "agent_name": record["agent_name"],
                "status": record["status"], "agent_run_id": f"ar_record{len(records)}"}

    args = dict(service=service,
                diagnosis_judge=lambda c: {"cause": "capacity", "evidence_refs": [c["metric_id"]]},
                recovery_judge=lambda c: {"decision": "select", "action": "bounded_queue_adjust",
                    "reason": "capacity", "evidence_refs": c["evidence_refs"]}, persist_run=save)
    return args, records


def test_candidate_requires_two_saved_runs_and_uses_recovery_id():
    args, records = setup_job()
    result = prepare_healing_job("inc_case", **args)
    assert [r["agent_name"] for r in records] == ["diagnosis", "recovery"]
    assert all(r["status"] == "ok" and r["started_at"] <= r["ended_at"] for r in records)
    assert result["submission_candidate"] == {
        "incident_id": "inc_case", "agent_run_id": "ar_record2", "body": result["a19_body"]}
    assert result["diagnosis_record"]["agent_run_id"] == "ar_record1"
    assert result["diagnosis_record"]["hypotheses"][0]["cause"] == "capacity"
    args["service"].healing_service.submit_plan.assert_not_called()


@pytest.mark.parametrize("fail_at", [1, 2])
def test_save_failure_removes_body_and_never_submits(fail_at):
    args, records = setup_job()
    original = args["persist_run"]
    def save(record):
        if len(records) + 1 == fail_at:
            raise RuntimeError("secret exception text")
        return original(record)
    args["persist_run"] = save
    result = prepare_healing_job("inc_case", **args)
    assert result["reason"] == "agent_run_save_failed"
    assert result["a19_body"] is result["submission_candidate"] is None
    assert "secret" not in str(result)
    args["service"].healing_service.submit_plan.assert_not_called()


@pytest.mark.parametrize("change", [
    {"incident_id": "inc_other"}, {"agent_name": "festival"},
    {"status": "failed"}, {"agent_run_id": "bad"},
])
def test_invalid_persistence_receipt_blocks_submission(change):
    args, _ = setup_job()
    original = args["persist_run"]
    args["persist_run"] = lambda r: {**original(r), **change}
    result = prepare_healing_job("inc_case", **args)
    assert result["reason"] == "invalid_agent_run_receipt"
    assert result["submission_candidate"] is result["a19_body"] is None


def test_uncertain_diagnosis_saved_without_fabricating_recovery_execution():
    args, records = setup_job()
    args["diagnosis_judge"] = lambda c: {"cause": "uncertain", "evidence_refs": [c["metric_id"]]}
    args["recovery_judge"] = Mock()
    result = prepare_healing_job("inc_case", **args)
    assert result["reason"] == "cause_uncertain"
    assert [r["agent_name"] for r in records] == ["diagnosis"]
    assert result["submission_candidate"] is None
    assert result["diagnosis_record"]["hypotheses"] == []
    assert "cause_uncertain" in result["diagnosis_record"]["unknowns"]
    args["recovery_judge"].assert_not_called()


@pytest.mark.parametrize("error,status", [(TimeoutError, "timeout"), (RuntimeError, "failed")])
def test_model_failure_is_saved_without_exception_text(error, status):
    args, records = setup_job()
    args["diagnosis_judge"] = Mock(side_effect=error("private token"))
    result = prepare_healing_job("inc_case", **args)
    assert records[0]["status"] == status
    assert result["submission_candidate"] is None
    assert "private token" not in str(records) + str(result)
    assert result["diagnosis_record"] is None


def test_forbidden_recovery_is_not_a_successful_run():
    args, records = setup_job()
    args["recovery_judge"] = lambda c: {"decision": "select", "action": "rollback",
                                       "evidence_refs": c["evidence_refs"]}
    result = prepare_healing_job("inc_case", **args)
    assert records[-1]["status"] == "schema_error"
    assert result["submission_candidate"] is None


def test_invalid_observation_does_not_invent_execution_records():
    args, records = setup_job()
    args["service"].build_diagnosis_input.return_value = {}
    result = prepare_healing_job("inc_case", **args)
    assert not records
    assert result["reason"] == "invalid_observation"


def test_same_run_id_cannot_be_used_for_both_agents():
    args, _ = setup_job()
    original = args["persist_run"]
    args["persist_run"] = lambda r: {**original(r), "agent_run_id": "ar_same123"}
    result = prepare_healing_job("inc_case", **args)
    assert result["reason"] == "invalid_agent_run_receipt"
    assert result["submission_candidate"] is result["a19_body"] is None


def test_recovery_timeout_saves_both_stages_without_submission():
    args, records = setup_job()
    args["recovery_judge"] = Mock(side_effect=TimeoutError("sensitive detail"))
    result = prepare_healing_job("inc_case", **args)
    assert [r["status"] for r in records] == ["ok", "timeout"]
    assert result["submission_candidate"] is result["a19_body"] is None
    assert "sensitive detail" not in str(result) + str(records)


def test_policy_revocation_after_recovery_blocks_candidate_even_with_saved_runs():
    args, records = setup_job()
    backend = args["service"].healing_service
    initial = backend.allowed_actions.return_value
    revoked = Mock()
    revoked.model_dump.return_value = {**initial.model_dump.return_value, "allowed": [],
        "not_allowed": [{"action": "bounded_queue_adjust", "reason": "revoked"}]}
    backend.allowed_actions.side_effect = [initial, revoked]
    result = prepare_healing_job("inc_case", **args)
    assert len(records) == 2
    assert result["reason"] == "a18_recheck_rejected"
    assert result["submission_candidate"] is result["a19_body"] is None

@pytest.mark.parametrize("change", ["version", "exhausted", "other_incident", "active_limit"])
def test_policy_changes_during_judgment_block_worker_candidate(change):
    from copy import deepcopy

    args, records = setup_job()
    backend = args["service"].healing_service
    initial = backend.allowed_actions.return_value
    fresh_policy = deepcopy(initial.model_dump.return_value)
    if change == "version":
        fresh_policy["policy_version"] = "v2"
    elif change == "exhausted":
        fresh_policy["limits"]["attempts_used"] = 3
    elif change == "other_incident":
        fresh_policy["incident_id"] = "inc_other"
    else:
        fresh_policy["active_actions"] = [{"action": "bounded_queue_adjust"}]
    fresh = Mock()
    fresh.model_dump.return_value = fresh_policy
    backend.allowed_actions.side_effect = [initial, fresh]

    result = prepare_healing_job("inc_case", **args)

    assert backend.allowed_actions.call_count == 2
    assert len(records) == 2
    assert all(record["status"] == "ok" for record in records)
    assert result["decision"] == "defer"
    assert result["reason"] == "a18_recheck_rejected"
    assert result["submission_candidate"] is result["a19_body"] is None
    backend.submit_plan.assert_not_called()