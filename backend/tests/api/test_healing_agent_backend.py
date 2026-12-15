"""Agent adapter + committed backend interfaces; no automatic worker or model."""

from copy import deepcopy
from uuid import uuid4
from unittest.mock import Mock

import pytest
from sqlalchemy import text

from api.errors import ApiError
from api.services import healing
from agents.healing_worker_adapter import prepare_healing_job

if not hasattr(healing, "record_agent_run") or not hasattr(healing, "submit_agent_plan"):
    pytest.skip("Agent storage/submission backend merge required", allow_module_level=True)

from .test_healing_postgres import healing_db, make_simulation, make_incident

pytestmark = pytest.mark.db


def prepare(iid, *, persist_run=None):
    return prepare_healing_job(iid, service=healing,
        persist_run=persist_run or healing.record_agent_run,
        diagnosis_judge=lambda c: {"cause": "capacity", "evidence_refs": [c["metric_id"]]},
        recovery_judge=lambda c: {"decision": "select", "action": "bounded_queue_adjust",
                                 "reason": "fixture capacity", "evidence_refs": c["evidence_refs"]})


def persist_diagnosis_and_submit(job, identity, key):
    # Mirrors the agreed caller sequence, not the production worker itself.
    if job["diagnosis_record"]:
        healing.record_diagnosis(**job["diagnosis_record"])
    if candidate := job["submission_candidate"]:
        return healing.submit_agent_plan(candidate["incident_id"], candidate["body"],
            agent_run_id=candidate["agent_run_id"], submitted_by=identity,
            idempotency_key=key, request_id="req_AGENTCONNECT")


def counts(engine, iid):
    with engine.connect() as db:
        return tuple(db.scalar(text("SELECT count(*) FROM " + table + " WHERE incident_id=:iid"),
                               {"iid": iid}) for table in
                     ("agent_runs", "incident_diagnostics", "recovery_plans",
                      "recovery_reservations", "recovery_attempts"))


def test_committed_run_diagnosis_submission_and_replays(make_incident, healing_db):
    iid, _, _ = make_incident()
    records, receipts = [], []
    def save(record):
        records.append(deepcopy(record))
        receipt = healing.record_agent_run(record)
        receipts.append(receipt)
        return receipt
    job = prepare(iid, persist_run=save)
    assert job["decision"] == "candidate", job
    identity, key = uuid4(), uuid4()  # Synthetic UUID; no service authentication claim.
    first = persist_diagnosis_and_submit(job, identity, key)
    second = persist_diagnosis_and_submit(job, identity, key)
    assert first == second
    assert first["decided_by"] == "recovery_agent"
    assert first["execution"] == "scheduled_by_policy_gate"
    for record, receipt in zip(records, receipts):
        assert healing.record_agent_run(record) == receipt
        assert healing.record_agent_run(record, agent_run_id=receipt["agent_run_id"]) == receipt
    assert counts(healing_db[0], iid) == (2, 1, 1, 1, 0)
    with healing_db[0].connect() as db:
        assert db.scalar(text("SELECT submitted_by FROM recovery_plans WHERE incident_id=:iid"),
                         {"iid": iid}) == identity
    with pytest.raises(ApiError) as reused:
        persist_diagnosis_and_submit(job, identity, uuid4())
    assert (reused.value.status, reused.value.code) == (409, "AGENT_RUN_ALREADY_SUBMITTED")
    assert counts(healing_db[0], iid) == (2, 1, 1, 1, 0)


def test_recovery_record_save_failure_has_no_candidate_or_reservation(make_incident, healing_db):
    iid, _, _ = make_incident()
    def save(record):
        if record["agent_name"] == "recovery":
            raise ApiError(503, "TEST_STORE_UNAVAILABLE", "injected storage failure")
        return healing.record_agent_run(record)
    job = prepare(iid, persist_run=save)
    assert job["reason"] == "agent_run_save_failed"
    assert job["submission_candidate"] is None
    assert persist_diagnosis_and_submit(job, uuid4(), uuid4()) is None
    assert counts(healing_db[0], iid) == (1, 1, 0, 0, 0)


def test_diagnosis_save_failure_stops_before_submission(make_incident, healing_db, monkeypatch):
    iid, _, _ = make_incident()
    job = prepare(iid)
    submit = Mock()
    monkeypatch.setattr(healing, "submit_agent_plan", submit)
    monkeypatch.setattr(healing, "record_diagnosis", Mock(
        side_effect=ApiError(503, "TEST_STORE_UNAVAILABLE", "injected storage failure")))
    with pytest.raises(ApiError):
        persist_diagnosis_and_submit(job, uuid4(), uuid4())
    submit.assert_not_called()
    assert counts(healing_db[0], iid) == (2, 0, 0, 0, 0)


@pytest.mark.parametrize("case", ["missing", "wrong_role", "other_incident", "unfinished", "failed"])
def test_automatic_submission_rejects_invalid_recovery_id(case, make_incident, healing_db):
    iid, _, _ = make_incident()
    records = []
    def save(record):
        records.append(deepcopy(record))
        return healing.record_agent_run(record)
    job = prepare(iid, persist_run=save)
    candidate = job["submission_candidate"]
    if case == "missing":
        run_id = None
    elif case == "wrong_role":
        run_id = job["diagnosis_record"]["agent_run_id"]
    elif case == "other_incident":
        other, _, _ = make_incident()
        run_id = prepare(other)["submission_candidate"]["agent_run_id"]
    elif case == "unfinished":
        run_id = "ar_" + uuid4().hex[:20]
        # An unfinished historical row cannot be produced by the final-record API.
        with healing_db[0].begin() as db:
            db.execute(text("""INSERT INTO agent_runs
                (agent_run_id,incident_id,agent_name,status,started_at,ended_at)
                VALUES (:rid,:iid,'recovery','ok',now(),NULL)"""), {"rid": run_id, "iid": iid})
    else:
        run_id = healing.record_agent_run({**records[-1], "status": "failed"},
                                          agent_run_id="ar_" + uuid4().hex[:20])["agent_run_id"]
    with pytest.raises(ApiError) as rejected:
        healing.submit_agent_plan(iid, candidate["body"], agent_run_id=run_id,
            submitted_by=uuid4(), idempotency_key=uuid4(), request_id="req_AGENTREJECT")
    assert rejected.value.status == 422
    assert counts(healing_db[0], iid)[2:] == (0, 0, 0)
