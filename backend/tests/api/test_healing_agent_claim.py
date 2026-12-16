"""Claim-aware Agent integration with fixed judges, not a production worker."""

from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import text

from api.errors import ApiError
from api.services import healing

if not hasattr(healing, "claim_incident_for_agent"):
    pytest.skip("incident claim backend merge required", allow_module_level=True)

from .test_healing_postgres import (
    healing_db, make_simulation, make_incident, make_claim_incident, expire_claim,
)
from .test_healing_agent_backend import prepare, counts

pytestmark = pytest.mark.db


def claim(worker):
    return healing.claim_incident_for_agent(worker, failure_domains=["internal_route"])


def prepared(iid, token, records=None):
    def save(record):
        if records is not None:
            records.append(deepcopy(record))
        return healing.record_agent_run(record, claim_token=token)
    return prepare(iid, persist_run=save)


def submit(job, token, identity, key):
    healing.record_diagnosis(**job["diagnosis_record"], claim_token=token)
    candidate = job["submission_candidate"]
    return healing.submit_agent_plan(candidate["incident_id"], candidate["body"],
        agent_run_id=candidate["agent_run_id"], submitted_by=identity,
        idempotency_key=key, request_id="req_CLAIMAGENT", claim_token=token)


def test_claim_agent_storage_and_reservation_replay(make_claim_incident, healing_db):
    iid = make_claim_incident(domain="internal_route")
    first_claim = claim("fixture-worker-one")
    assert first_claim["incident_id"] == iid
    other = claim("fixture-worker-two")
    assert other is None or other["incident_id"] != iid
    token = first_claim["claim_token"]
    records = []
    job = prepared(iid, token, records)
    assert job["decision"] == "candidate"
    identity, key = uuid4(), uuid4()
    first = submit(job, token, identity, key)
    # First response is discarded by the caller; reuse the same prepared decision.
    assert submit(job, token, identity, key) == first
    assert first["execution"] == "scheduled_by_policy_gate"
    assert counts(healing_db[0], iid) == (2, 1, 1, 1, 0)
    for record, receipt in zip(records, job["agent_runs"]):
        assert healing.record_agent_run(record, claim_token=token)["agent_run_id"] == receipt["agent_run_id"]


@pytest.mark.parametrize("reclaim", [False, True])
def test_expired_claim_blocks_all_agent_writes(reclaim, make_claim_incident, healing_db):
    iid = make_claim_incident(domain="internal_route")
    old = claim("fixture-old-worker")
    records = []
    old_job = prepared(iid, old["claim_token"], records)
    assert old_job["decision"] == "candidate"
    expire_claim(healing_db[0], iid)  # DB clock fixture, no real lease wait.
    if reclaim:
        current = claim("fixture-new-worker")
        assert current["incident_id"] == iid
        assert current["fencing_seq"] > old["fencing_seq"]
    before = counts(healing_db[0], iid)
    calls = [
        lambda: healing.record_agent_run(records[0], claim_token=old["claim_token"]),
        lambda: healing.record_diagnosis(**old_job["diagnosis_record"], claim_token=old["claim_token"]),
        lambda: submit(old_job, old["claim_token"], uuid4(), uuid4()),
        lambda: healing.submit_agent_plan(iid, old_job["submission_candidate"]["body"],
            agent_run_id=old_job["submission_candidate"]["agent_run_id"],
            submitted_by=uuid4(), idempotency_key=uuid4(), request_id="req_STALECLAIM",
            claim_token=old["claim_token"]),
    ]
    for call in calls:
        with pytest.raises(ApiError) as caught:
            call()
        assert (caught.value.status, caught.value.code) == (409, "INCIDENT_CLAIM_LOST")
        assert counts(healing_db[0], iid) == before
    if reclaim:
        new_job = prepared(iid, current["claim_token"])
        assert new_job["submission_candidate"]["agent_run_id"] != old_job["submission_candidate"]["agent_run_id"]
        submit(new_job, current["claim_token"], uuid4(), uuid4())
        assert counts(healing_db[0], iid) == (4, 1, 1, 1, 0)


def test_claim_loss_during_record_save_removes_submission(make_claim_incident, healing_db):
    iid = make_claim_incident(domain="internal_route")
    owned = claim("fixture-worker")
    def save(record):
        if record["agent_name"] == "recovery":
            expire_claim(healing_db[0], iid)
        return healing.record_agent_run(record, claim_token=owned["claim_token"])
    job = prepare(iid, persist_run=save)
    assert job["reason"] == "agent_run_save_failed"
    assert job["submission_candidate"] is None
    assert counts(healing_db[0], iid) == (1, 0, 0, 0, 0)


def test_claim_required_on_diagnosis_storage_before_submission(make_claim_incident, healing_db):
    iid = make_claim_incident(domain="internal_route")
    owned = claim("fixture-worker")
    job = prepared(iid, owned["claim_token"])
    with pytest.raises(ApiError) as caught:
        healing.record_diagnosis(**job["diagnosis_record"])
    assert (caught.value.status, caught.value.code) == (409, "INCIDENT_CLAIMED")
    assert counts(healing_db[0], iid) == (2, 0, 0, 0, 0)
    submit(job, owned["claim_token"], uuid4(), uuid4())
    assert counts(healing_db[0], iid) == (2, 1, 1, 1, 0)


@pytest.mark.parametrize("save_diagnosis_first", [False, True])
def test_expiry_after_candidate_blocks_next_storage_or_submission(
        save_diagnosis_first, make_claim_incident, healing_db):
    iid = make_claim_incident(domain="internal_route")
    owned = claim("fixture-boundary-worker")
    token = owned["claim_token"]
    job = prepared(iid, token)
    assert job["submission_candidate"] is not None
    if save_diagnosis_first:
        healing.record_diagnosis(**job["diagnosis_record"], claim_token=token)
    expire_claim(healing_db[0], iid)
    candidate = job["submission_candidate"]
    with pytest.raises(ApiError) as caught:
        if save_diagnosis_first:
            healing.submit_agent_plan(iid, candidate["body"], agent_run_id=candidate["agent_run_id"],
                submitted_by=uuid4(), idempotency_key=uuid4(), request_id="req_EXPIREBOUNDARY",
                claim_token=token)
        else:
            submit(job, token, uuid4(), uuid4())
    assert (caught.value.status, caught.value.code) == (409, "INCIDENT_CLAIM_LOST")
    assert counts(healing_db[0], iid) == (2, int(save_diagnosis_first), 0, 0, 0)


def test_hold_limit_caps_renewal_and_expired_candidate_is_rejected(make_claim_incident, healing_db):
    iid = make_claim_incident(domain="internal_route")
    owned = claim("fixture-hold-worker")
    token = owned["claim_token"]
    job = prepared(iid, token)
    assert job["submission_candidate"] is not None
    # Move only this fixture's DB clock boundaries; no ten-minute sleep.
    with healing_db[0].begin() as db:
        db.execute(text("""UPDATE incident_agent_claims
            SET claimed_at=now()-interval '9 minutes',
                lease_expires_at=now()+interval '30 seconds',
                hold_until=now()+interval '1 minute'
            WHERE incident_id=:iid"""), {"iid": iid})
    renewed = healing.renew_incident_claim(iid, token)
    assert renewed["lease_expires_at"] == renewed["hold_until"]
    assert healing.renew_incident_claim(iid, token)["lease_expires_at"] == renewed["hold_until"]
    with healing_db[0].begin() as db:
        db.execute(text("""UPDATE incident_agent_claims
            SET claimed_at=now()-interval '11 minutes',
                lease_expires_at=now()-interval '1 minute',
                hold_until=now()-interval '1 minute'
            WHERE incident_id=:iid"""), {"iid": iid})
    for operation in (lambda: healing.renew_incident_claim(iid, token),
                      lambda: submit(job, token, uuid4(), uuid4())):
        with pytest.raises(ApiError) as caught:
            operation()
        assert (caught.value.status, caught.value.code) == (409, "INCIDENT_CLAIM_LOST")
    assert counts(healing_db[0], iid) == (2, 0, 0, 0, 0)
