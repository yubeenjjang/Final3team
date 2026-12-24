"""Real claim/run storage and Redis, fixed defer decisions, synthetic time windows."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from api.jobs.healing_worker import AutoHealingWorker, W48HealingServiceFacade
from api.services import healing
from tests.healing import test_w49_w50_step2_execution as fixtures
from tests.healing import test_w49_w50_step3_worker as helpers

ephemeral_postgres_urls = fixtures.ephemeral_postgres_urls
ephemeral_redis_url = fixtures.ephemeral_redis_url
isolated_healing_db = fixtures.isolated_healing_db


@pytest.mark.parametrize("ending", ["exhausted", "natural"])
def test_agent_defer_releases_rechecks_and_finishes(isolated_healing_db, ephemeral_redis_url, ending):
    # The module shares a disposable DB: use disjoint metric windows per case.
    iid, _ = helpers._create_live_overload_incident(minutes_ago=60 if ending == "exhausted" else 90)
    calls = {"diagnosis": 0, "recovery": 0}
    diagnosis, _ = helpers._make_fixed_judges(calls)
    reads = []

    def defer(context):
        calls["recovery"] += 1
        return {"decision": "defer", "action": None, "reason": "model_deferred",
                "evidence_refs": context["evidence_refs"]}

    class ObservedService(W48HealingServiceFacade):
        series = []

        def build_diagnosis_input(self, incident_id):
            reads.append(incident_id)
            return healing.build_diagnosis_input(incident_id)

        def route_metrics(self, query):
            return SimpleNamespace(series=self.series)

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            prefix = "defer-lifecycle:" + uuid4().hex + ":"
            service = ObservedService()
            worker = AutoHealingWorker(worker_id="defer-lifecycle", redis=redis,
                diagnosis_judge=diagnosis, recovery_judge=defer, allow_b1_fallback=True,
                service=service, key_prefix=prefix, active_key=prefix + "active")
            first = await worker.process_one_incident()
            assert first.status == "no_candidate" and first.detail == "model_deferred"
            with healing.store.transaction() as db:
                claim = db.execute(text("SELECT released_at,retry_not_before,release_reason "
                    "FROM incident_agent_claims WHERE incident_id=:id"), {"id": iid}).mappings().one()
            assert claim["released_at"] is not None
            assert claim["release_reason"] == "agent_deferred:no_candidate"
            delay = (claim["retry_not_before"] - claim["released_at"]).total_seconds()
            assert 299 <= delay <= 301
            assert iid in {x["incident_id"] for x in worker._find_deferred_open_incidents()}
            assert (await worker.process_one_incident()).status == "idle"
            assert calls == {"diagnosis": 1, "recovery": 1}

            if ending == "exhausted":
                for _ in range(2):
                    # Simulate the configured wait becoming due, without a real 5-minute sleep.
                    with healing.store.transaction() as db:
                        db.execute(text("UPDATE incident_agent_claims SET retry_not_before="
                            "statement_timestamp()-interval '1 second' WHERE incident_id=:id"), {"id": iid})
                    assert (await worker.process_one_incident()).status == "no_candidate"
                assert calls == {"diagnosis": 3, "recovery": 3}
                assert len(reads) >= 3
                assert (await worker.process_one_incident()).status == "idle"
                with healing.store.transaction() as db:
                    due = db.execute(text("SELECT retry_not_before FROM incident_agent_claims "
                                          "WHERE incident_id=:id"), {"id": iid}).scalar_one()
                now = due + timedelta(seconds=1)
            else:
                now = datetime.now(timezone.utc) + timedelta(seconds=301)
                start = now - timedelta(seconds=300)
                service.series = [dict(window_at=start + timedelta(seconds=10*i),
                    offered_requests=10, accepted_count=10, valid_completed_count=10,
                    rejections=0, timeouts=0, errors=0, p95_ms=1000, p50_ms=500) for i in range(30)]
            assert await worker.reconcile_deferred_incidents(evaluated_at=now) == [iid]
            assert await worker.reconcile_deferred_incidents(evaluated_at=now) == []
            with healing.store.transaction() as db:
                row = db.execute(text("SELECT i.status,o.final_mode,o.mttr_s FROM incident_logs i "
                    "JOIN incident_outcomes o USING(incident_id) WHERE incident_id=:id"), {"id": iid}).mappings().one()
                reservations = db.scalar(text("SELECT count(*) FROM recovery_reservations WHERE incident_id=:id"), {"id": iid})
                attempts = db.scalar(text("SELECT count(*) FROM recovery_attempts WHERE incident_id=:id"), {"id": iid})
                closes = db.scalar(text("SELECT count(*) FROM incident_events WHERE incident_id=:id "
                                        "AND to_status='closed'"), {"id": iid})
            assert row["status"] == "closed" and closes == 1
            assert row["final_mode"] == ("unresolved" if ending == "exhausted" else "normal_recovered")
            assert reservations == attempts == 0
            if ending == "exhausted":
                assert row["mttr_s"] is None
            print("DEFER_LIFECYCLE " + json.dumps({"incident_id": iid, "ending": ending,
                "final_mode": row["final_mode"], "mttr_s": row["mttr_s"], "retry_delay_s": delay,
                "judges": calls, "input_reads": len(reads), "reservations": reservations,
                "attempts": attempts, "close_events": closes, "live_model_calls": 0}), flush=True)

    asyncio.run(run())
