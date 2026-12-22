"""Recovery duplicate rejection must not masquerade as a lost claim."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.jobs.healing_worker import AutoHealingWorker
from api.services.healing import ApiError

from sqlalchemy import text
from api.services import healing
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident


@pytest.mark.parametrize("code", ["DUPLICATE_PLAN", "AGENT_RUN_ALREADY_SUBMITTED"])
@pytest.mark.parametrize("stolen", [False, True])
def test_duplicate_409_releases_only_own_claim(monkeypatch, code, stolen):
    class Service:
        def __init__(self):
            self.owner = "mine"
            self.release_reasons = []

        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "mine",
                    "lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)}

        def release_incident_claim(self, incident_id, claim_token, *, reason):
            # Models the service's locked compare-and-release operation.
            if claim_token != self.owner:
                raise ApiError(409, "INCIDENT_CLAIM_LOST", "claim lost")
            self.release_reasons.append(reason)
            self.owner = None

    service = Service()
    worker = AutoHealingWorker(worker_id="test", redis=SimpleNamespace(), service=service,
                               diagnosis_judge=lambda _: {}, recovery_judge=lambda _: {},
                               renew_interval_s=3600)

    async def reject(*args):
        if stolen:
            service.owner = "other"
        raise ApiError(409, code, "duplicate")

    monkeypatch.setattr(worker, "_run_claimed_incident", reject)
    result = asyncio.run(worker.process_one_incident())
    assert result.status == ("claim_lost_409" if stolen else "duplicate_rejected")
    assert service.owner == ("other" if stolen else None)
    assert service.release_reasons == ([] if stolen else [f"duplicate_rejected:{code}"])


def test_real_claim_loss_never_releases(monkeypatch):
    class Service:
        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "mine",
                    "lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)}

        def release_incident_claim(self, *args, **kwargs):
            pytest.fail("a lost claim must not be released")

    worker = AutoHealingWorker(worker_id="test", redis=SimpleNamespace(), service=Service(),
                               diagnosis_judge=lambda _: {}, recovery_judge=lambda _: {},
                               renew_interval_s=3600)

    async def reject(*args):
        raise ApiError(409, "INCIDENT_CLAIM_LOST", "claim lost")

    monkeypatch.setattr(worker, "_run_claimed_incident", reject)
    assert asyncio.run(worker.process_one_incident()).status == "claim_lost_409"


@pytest.mark.parametrize("code", ["DUPLICATE_PLAN", "AGENT_RUN_ALREADY_SUBMITTED"])
@pytest.mark.parametrize("stolen", [False, True])
def test_duplicate_409_uses_atomic_db_claim_release(
    monkeypatch, isolated_healing_db, ephemeral_redis_url, code, stolen,
):
    from redis.asyncio import Redis

    slot = (2 if stolen else 0) + (1 if code == "AGENT_RUN_ALREADY_SUBMITTED" else 0)
    incident_id, _ = _create_live_overload_incident(minutes_ago=35 + 20 * slot)
    other = {}

    async def reject(*args):
        if stolen:
            with healing.store.transaction() as db:
                db.execute(text("UPDATE incident_agent_claims SET "
                                "claimed_at=statement_timestamp()-interval '60 seconds', "
                                "lease_expires_at=statement_timestamp()-interval '1 second' "
                                "WHERE incident_id=:iid"),
                           {"iid": incident_id})
            claim = healing.claim_incident_for_agent("other-worker", failure_domains=["internal_route"])
            assert claim is not None and claim["incident_id"] == incident_id
            other.update(claim)
        raise ApiError(409, code, "duplicate")

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            worker = AutoHealingWorker(worker_id="first-worker", redis=redis,
                                       diagnosis_judge=lambda _: {}, recovery_judge=lambda _: {},
                                       renew_interval_s=3600)
            monkeypatch.setattr(worker, "_run_claimed_incident", reject)
            return await worker.process_one_incident()

    receipt = asyncio.run(run())
    assert receipt.status == ("claim_lost_409" if stolen else "duplicate_rejected"), receipt.detail
    with healing.store.transaction(read_only=True) as db:
        claim = db.execute(text("SELECT claim_token, released_at, release_reason "
                                "FROM incident_agent_claims WHERE incident_id=:iid"),
                           {"iid": incident_id}).mappings().one()
    if stolen:
        assert claim["claim_token"] == other["claim_token"]
        assert claim["released_at"] is None
        assert healing.renew_incident_claim(incident_id, other["claim_token"])["worker_id"] == "other-worker"
    else:
        assert claim["released_at"] is not None
        assert claim["release_reason"] == f"duplicate_rejected:{code}"
