"""STEP 5-13: natural close is atomic and retryable on a disposable PostgreSQL."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from api.errors import ApiError
from api.jobs.healing_worker import AutoHealingWorker
from api.repositories import healing as store
from api.services import healing as healing_service
from shared.db import session as sessions
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)


def _incident(engine, *, detected_at: datetime) -> str:
    iid = "inc_" + uuid4().hex[:16]
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO public.incident_logs
                (incident_id, failure_domain, detected_at, detection_rule, injected_test, before_metrics)
            VALUES (:iid, 'internal_route', :at, 'p95_ms > 3000', true, '{}'::jsonb)
        """), {"iid": iid, "at": detected_at})
        db.execute(text("""
            INSERT INTO public.incident_agent_claims
                (incident_id, worker_id, claim_token, fencing_seq, claimed_at, lease_expires_at,
                 hold_until, released_at, release_reason, updated_at)
            VALUES (:iid, 'step5-13-test', :token, 1, :at, :at + interval '1 minute',
                    :at + interval '10 minutes', :at + interval '2 minutes',
                    'b1_deferred:policy_rejected', :at + interval '2 minutes')
        """), {"iid": iid, "token": "ict_0" + uuid4().hex[:25].upper(), "at": detected_at})
    return iid


def _state(engine, iid):
    with engine.connect() as db:
        incident = db.execute(text("SELECT status, closed_at FROM public.incident_logs WHERE incident_id=:iid"), {"iid": iid}).one()
        outcome = db.execute(text("SELECT final_mode FROM public.incident_outcomes WHERE incident_id=:iid"), {"iid": iid}).scalar_one_or_none()
        events = db.execute(text("""
            SELECT from_status, to_status, actor, occurred_at
            FROM public.incident_events WHERE incident_id=:iid ORDER BY event_id
        """), {"iid": iid}).all()
    return incident, outcome, events


def _worker(service):
    worker = object.__new__(AutoHealingWorker)
    worker.service = service
    return worker


def test_natural_close_retries_atomically_and_survives_restart(monkeypatch, isolated_healing_db):
    engine, _ = isolated_healing_db
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        iid = _incident(engine, detected_at=now - timedelta(minutes=6))
        worker = _worker(SimpleNamespace(store=store))
        metrics = {"offered_requests": 30, "valid_completed_count": 30}
        assert worker._close_deferred_incident_if_eligible(iid, closed_at=now, after_metrics=metrics)
        incident, outcome, events = _state(engine, iid)
        assert incident == ("closed", now)
        assert outcome == "normal_recovered"
        assert events == [("open", "closed", "rule_policy", now)]
        assert not worker._close_deferred_incident_if_eligible(iid, closed_at=now, after_metrics=metrics)
        assert not _worker(SimpleNamespace(store=store))._close_deferred_incident_if_eligible(
            iid, closed_at=now, after_metrics=metrics
        )
        assert len(_state(engine, iid)[2]) == 1

        retry_iid = _incident(engine, detected_at=now - timedelta(minutes=6))
        append_event = store.append_event

        def fail_event(*args, **kwargs):
            raise ApiError(500, "TEST_EVENT_FAILURE", "injected event failure", False)

        monkeypatch.setattr(store, "append_event", fail_event)
        try:
            with pytest.raises(ApiError):
                worker._close_deferred_incident_if_eligible(retry_iid, closed_at=now, after_metrics=metrics)
            incident, outcome, events = _state(engine, retry_iid)
            assert incident == ("open", None) and outcome is None and events == []
        finally:
            monkeypatch.setattr(store, "append_event", append_event)
        assert worker._close_deferred_incident_if_eligible(retry_iid, closed_at=now, after_metrics=metrics)
        assert len(_state(engine, retry_iid)[2]) == 1
    finally:
        engine.dispose()


def test_healthy_deferred_incident_closes_on_reconcile(monkeypatch, isolated_healing_db, ephemeral_redis_url):
    engine, _ = isolated_healing_db
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(minutes=5)
    iid = _incident(engine, detected_at=start - timedelta(minutes=1))
    series = [dict(window_at=start + timedelta(seconds=i * 10), offered_requests=10,
                   accepted_count=10, valid_completed_count=10, rejections=0, timeouts=0,
                   errors=0, p95_ms=1000, p50_ms=500) for i in range(30)]
    service = SimpleNamespace(store=store, route_metrics=lambda _: SimpleNamespace(series=series))

    async def reconcile_twice():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            assert await redis.ping()
            worker = AutoHealingWorker(
                worker_id="step5-13-test", redis=redis,
                diagnosis_judge=lambda _: pytest.fail("model call"),
                recovery_judge=lambda _: pytest.fail("model call"),
                decision_mode="b1", service=service,
            )
            first = await worker.reconcile_deferred_incidents(evaluated_at=now)
            second = await worker.reconcile_deferred_incidents(evaluated_at=now)
            return first, second

    try:
        assert asyncio.run(reconcile_twice()) == ([iid], [])
        assert _state(engine, iid)[1] == "normal_recovered"
    finally:
        engine.dispose()


def test_schema_error_is_not_reported_as_transient_outage(monkeypatch, isolated_healing_db):
    engine, _ = isolated_healing_db
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    try:
        with pytest.raises(ApiError) as caught, store.transaction() as db:
            db.execute(text("SELECT changed_at FROM public.incident_events LIMIT 1"))
        assert (caught.value.status, caught.value.code, caught.value.retryable) == (
            500, "HEALING_STORE_QUERY_INVALID", False,
        )
        assert "changed_at" not in str(caught.value)
    finally:
        engine.dispose()


def test_agent_deferred_natural_and_exhausted_close(monkeypatch, isolated_healing_db):
    engine, _ = isolated_healing_db
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    worker = _worker(SimpleNamespace(store=store))
    worker.claim_max_attempts = 3
    try:
        natural = _incident(engine, detected_at=now - timedelta(minutes=10))
        exhausted = _incident(engine, detected_at=now - timedelta(minutes=10))
        with engine.begin() as db:
            for iid, attempts in ((natural, 1), (exhausted, 3)):
                db.execute(text("UPDATE public.incident_logs SET status='diagnosing' WHERE incident_id=:iid"), {"iid": iid})
                db.execute(text("""UPDATE public.incident_agent_claims
                    SET release_reason='agent_deferred:no_candidate', fencing_seq=:attempts,
                        retry_not_before=:retry WHERE incident_id=:iid"""),
                    {"iid": iid, "attempts": attempts, "retry": now - timedelta(seconds=1)})
        assert worker._close_deferred_incident_if_eligible(
            natural, closed_at=now, after_metrics={"offered_requests": 10, "valid_completed_count": 10}
        )
        assert _state(engine, natural)[1] == "normal_recovered"
        assert worker._close_deferred_incident_if_eligible(
            exhausted, closed_at=now, after_metrics={}, unresolved=True
        )
        assert _state(engine, exhausted)[1] == "unresolved"
        assert not worker._close_deferred_incident_if_eligible(
            exhausted, closed_at=now, after_metrics={}, unresolved=True
        )
    finally:
        engine.dispose()


def test_agent_deferred_waits_five_minutes_and_stops_after_three_claims(monkeypatch, isolated_healing_db):
    engine, _ = isolated_healing_db
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    now = datetime.now(timezone.utc)
    try:
        iid = _incident(engine, detected_at=now - timedelta(minutes=10))
        with engine.begin() as db:
            db.execute(text("""UPDATE public.incident_agent_claims
                SET released_at=NULL, release_reason=NULL, retry_not_before=NULL,
                    claimed_at=statement_timestamp(),
                    lease_expires_at=statement_timestamp() + interval '1 minute',
                    hold_until=statement_timestamp() + interval '10 minutes'
                WHERE incident_id=:iid"""), {"iid": iid})
            token = db.scalar(text("SELECT claim_token FROM public.incident_agent_claims WHERE incident_id=:iid"), {"iid": iid})

        healing_service.release_incident_claim(iid, token, reason="agent_deferred:no_candidate")
        with engine.connect() as db:
            row = db.execute(text("""SELECT released_at, retry_not_before
                FROM public.incident_agent_claims WHERE incident_id=:iid"""), {"iid": iid}).one()
        assert timedelta(minutes=4, seconds=59) <= row.retry_not_before - row.released_at <= timedelta(minutes=5, seconds=1)
        assert healing_service.claim_incident_for_agent("retry-test", failure_domains=["internal_route"]) is None

        for expected_seq in (2, 3):
            with engine.begin() as db:
                db.execute(text("""UPDATE public.incident_agent_claims
                    SET retry_not_before=statement_timestamp() - interval '1 second'
                    WHERE incident_id=:iid"""), {"iid": iid})
            claim = healing_service.claim_incident_for_agent("retry-test", failure_domains=["internal_route"])
            assert claim is not None and claim["incident_id"] == iid and claim["fencing_seq"] == expected_seq
            healing_service.release_incident_claim(iid, claim["claim_token"], reason="agent_deferred:no_candidate")
        with engine.begin() as db:
            db.execute(text("""UPDATE public.incident_agent_claims
                SET retry_not_before=statement_timestamp() - interval '1 second'
                WHERE incident_id=:iid"""), {"iid": iid})
        assert healing_service.claim_incident_for_agent("retry-test", failure_domains=["internal_route"]) is None
    finally:
        engine.dispose()
