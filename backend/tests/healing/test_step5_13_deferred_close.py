"""STEP 5-13: natural close is atomic and retryable on a disposable PostgreSQL."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import create_engine, text

from api.errors import ApiError
from api.jobs.healing_worker import AutoHealingWorker
from api.repositories import healing as store
from shared.db import session as sessions


pytestmark = pytest.mark.db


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


def test_natural_close_retries_atomically_and_survives_restart(monkeypatch):
    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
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
        with engine.begin() as db:
            db.execute(text("""
                CREATE FUNCTION public.step513_reject_event() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  RAISE EXCEPTION 'step513 injected event failure';
                END $$
            """))
            db.execute(text("""
                CREATE TRIGGER step513_reject_event BEFORE INSERT ON public.incident_events
                FOR EACH ROW EXECUTE FUNCTION public.step513_reject_event()
            """))
        try:
            with pytest.raises(ApiError):
                worker._close_deferred_incident_if_eligible(retry_iid, closed_at=now, after_metrics=metrics)
            incident, outcome, events = _state(engine, retry_iid)
            assert incident == ("open", None) and outcome is None and events == []
        finally:
            with engine.begin() as db:
                db.execute(text("DROP TRIGGER step513_reject_event ON public.incident_events"))
                db.execute(text("DROP FUNCTION public.step513_reject_event()"))
        assert worker._close_deferred_incident_if_eligible(retry_iid, closed_at=now, after_metrics=metrics)
        assert len(_state(engine, retry_iid)[2]) == 1
    finally:
        engine.dispose()


def test_healthy_deferred_incident_closes_on_reconcile(monkeypatch):
    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(minutes=5)
    iid = _incident(engine, detected_at=start - timedelta(minutes=1))
    series = [dict(window_at=start + timedelta(seconds=i * 10), offered_requests=10,
                   accepted_count=10, valid_completed_count=10, rejections=0, timeouts=0,
                   errors=0, p95_ms=1000, p50_ms=500) for i in range(30)]
    service = SimpleNamespace(store=store, route_metrics=lambda _: SimpleNamespace(series=series))

    async def reconcile_twice():
        async with Redis.from_url(os.environ["TEST_REDIS_URL"], decode_responses=True) as redis:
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


def test_schema_error_is_not_reported_as_transient_outage(monkeypatch):
    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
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
