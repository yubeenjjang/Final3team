"""A06, A04 and A05 against PostgreSQL with offline route providers."""

import time
from datetime import datetime, timezone
from threading import Event

import pytest
from redis import Redis
from sqlalchemy import text

from api.jobs.assistant_queue import PostgresAssistantQueue
from api.jobs.assistant_runner import AgentResult
from api.repositories.route_store import RouteStore
from api.services import assistant, assistant_internal, real_routes
from api.services.assistant_destination import DESTINATION_TTL_SECONDS, destination_key
from tests.routes.test_p18_route_store_db import festival_id, route_engine
from tests.routes.test_p9_real_routes import Clock, FakeProvider, FakeQuota

from .test_assistant_internal_route import (
    QUERY, RETURN_ROUTE, TEST_INTERNAL_TOKEN, TEST_ROUTE_SECRET, FakeRedis, _internal_headers,
)
from .test_assistant_postgres import database

pytestmark = pytest.mark.db


@pytest.fixture
def route_flow(database, festival_id, monkeypatch):
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_STORE", "db")
    monkeypatch.setenv("ROUTE_KEY_SECRET", TEST_ROUTE_SECRET)
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    redis = FakeRedis()
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)
    clock = Clock(datetime.now(timezone.utc))
    tmap, kakao = FakeProvider("tmap", clock, gate=Event()), FakeProvider("kakao", clock)
    service = real_routes.RealRouteService(
        tmap=lambda: tmap, kakao=lambda: kakao, quota=FakeQuota(),
        now=lambda: clock.now, store=RouteStore(),
    )
    monkeypatch.setattr(real_routes, "get_service", lambda: service)
    try:
        yield tmap, redis
    finally:
        tmap.gate.set()
        assert kakao.queries == kakao.searches == []


def _submit(client, request_id, headers=None, **fields):
    return client.post(
        QUERY, headers=headers, json={"request_id": request_id, "message": "귀가 경로 알려줘", **fields},
    )


def _register(client, festival_id, request_id, owner=None):
    destination = {"type": "place", "lat": 37.123456, "lng": 126.789123}
    response = _submit(client, request_id, owner, context={"festival_id": festival_id, "destination": destination})
    assert response.status_code == 202, response.json()
    run = response.json()
    queue = PostgresAssistantQueue()
    claim = queue.claim()
    assert claim.run_id == run["run_id"]
    loaded = queue.load(claim)
    assert loaded.query.context.destination.model_dump(exclude_none=True) == destination
    headers = _internal_headers(run["run_id"], run["conversation_id"])
    body = {"request_id": "first-worker-key", "festival_id": festival_id, "destination": destination}
    response = client.post(RETURN_ROUTE, headers=headers, json=body)
    assert response.status_code == 202, response.json()
    assert "X-Route-Access-Token" not in response.headers
    route = response.json()
    assert "route_access_token" not in route
    return queue, claim, run, route, headers, body


def _wait_ready(client, route, headers):
    deadline = time.monotonic() + 5
    while True:
        lookup = client.get(route["status_url"], headers=headers)
        assert lookup.status_code == 200, lookup.json()
        body = lookup.json()
        if body["route_status"] == "ready":
            assert body["completed_valid_route"] is True and body["route_candidates"]
            return
        assert body["route_status"] in ("queued", "processing") and time.monotonic() < deadline, body
        time.sleep(0.01)


def test_a06_postgres_route_registration_retry_followup_and_status(client, database, festival_id, route_flow):
    db, _, (owner, _), prefix = database
    tmap, redis = route_flow
    detail = client.get(f"/api/v1/festivals/{festival_id}")
    assert detail.status_code == 200 and detail.json()["festival_id"] == festival_id
    queue, claim, run, route, internal, body = _register(client, festival_id, prefix, owner)
    run_id, route_id = run["run_id"], route["route_request_id"]
    assert tmap.entered.wait(3)
    assert redis.ttls[destination_key(run_id)] == DESTINATION_TTL_SECONDS
    assert destination_key(run_id) not in redis.values
    with db.begin() as conn:
        stored = conn.execute(text("""
            SELECT r.run_id, r.destination_place_hash, a.execution_context
              FROM public.route_requests r JOIN public.assistant_runs a USING (run_id)
             WHERE r.route_request_id = :route_id
        """), {"route_id": route_id}).one()
        assert stored.run_id == run_id and len(stored.destination_place_hash) == 64
        assert "destination" not in stored.execution_context

    queue.finish(claim, AgentResult(error_code="AI_AGENT_FAILED"), retry=True)
    with db.begin() as conn:
        conn.execute(text("UPDATE public.assistant_runs SET next_attempt_at = now() WHERE run_id = :id"), {"id": run_id})
    retry = queue.claim()
    assert retry.run_id == run_id and retry.attempt == 2
    retried_context = queue.load(retry).query.context
    assert retried_context.destination is None and retried_context.route_request_id == route_id
    replay = client.post(RETURN_ROUTE, headers=internal, json={**body, "request_id": "retry-worker-key"})
    assert replay.status_code == 202 and replay.json() == route
    conflict = client.post(RETURN_ROUTE, headers=internal, json={**body, "travel_mode": "walk"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    queue.finish(retry, AgentResult(answer="모델이 만든 정류장 안내", route_request_id=route_id))
    pending = client.get(run["status_url"], headers=owner).json()
    assert pending["run_status"] == "succeeded"
    assert pending["route"] == {"status": "pending", "code": None, "retry_after_s": 2}
    assert pending["answer"] == assistant.ROUTE_PENDING_ANSWER
    route_token = pending["route_access_token"]
    assert route_token and route_token not in client.get(run["events_url"], headers=owner).text

    followup = _submit(client, prefix + "-next", owner, conversation_id=run["conversation_id"],
                       context={"route_request_id": route_id})
    assert followup.status_code == 202
    next_run = followup.json()
    next_claim = queue.claim()
    assert next_claim.run_id == next_run["run_id"]
    next_internal = _internal_headers(next_run["run_id"], next_run["conversation_id"])
    tmap.gate.set()
    _wait_ready(client, route, next_internal)
    ready = client.get(run["status_url"], headers=owner).json()
    assert ready["route"] == {"status": "ready", "code": None, "retry_after_s": None}
    assert ready["answer"] == assistant.ROUTE_ANSWER
    assert len(tmap.queries) == 1
    with db.begin() as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.route_requests WHERE run_id = :id"), {"id": run_id}) == 1
        conn.execute(text("UPDATE public.route_results SET queried_at = now() - interval '25 hours' WHERE route_request_id = :id"),
                     {"id": route_id})
    result_expired = client.get(run["status_url"], headers=owner).json()
    assert result_expired["route"] == {"status": "failed", "code": "ROUTE_RESULT_EXPIRED", "retry_after_s": None}
    with db.begin() as conn:
        conn.execute(text("""
            UPDATE public.route_requests SET submitted_at = now() - interval '11 minutes' WHERE route_request_id = :id
        """), {"id": route_id})
    assert client.get(route["status_url"], headers=next_internal).status_code == 401
    expired = _submit(client, prefix + "-expired", owner, conversation_id=run["conversation_id"],
                      context={"route_request_id": route_id})
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "UNAUTHORIZED"
    status = client.get(run["status_url"], headers=owner).json()
    assert status["route"] == {"status": "failed", "code": "ROUTE_ACCESS_EXPIRED", "retry_after_s": None}
    assert status["route_access_token"] is None


@pytest.mark.parametrize("logged_in", [True, False])
def test_a06_postgres_followup_rejects_other_owners(client, database, festival_id, route_flow, logged_in):
    db, _, (owner, other), prefix = database
    tmap, _ = route_flow
    queue, claim, run, route, internal, _ = _register(client, festival_id, prefix, owner if logged_in else None)
    tmap.gate.set()
    _wait_ready(client, route, internal)
    route_id = route["route_request_id"]
    queue.finish(claim, AgentResult(answer="안내", route_request_id=route_id))
    access = owner if logged_in else {"X-Run-Access-Token": run["run_access_token"]}
    other_identity = other if logged_in else {}
    other_conversation = _submit(client, prefix + "-other", other_identity).json()
    other_access = other_identity if logged_in else {"X-Run-Access-Token": other_conversation["run_access_token"]}
    invalid = [
        (None, access, route_id),
        (run["conversation_id"], other_access, route_id),
        (other_conversation["conversation_id"], other_access, route_id),
        (run["conversation_id"], access, "rr_000000"),
    ]
    if logged_in:
        second_conversation = _submit(client, prefix + "-owner-second", owner).json()
        invalid.append((second_conversation["conversation_id"], owner, route_id))
    else:
        invalid.append((run["conversation_id"], {**access, "Cookie": f"{assistant.ANONYMOUS_COOKIE}={'x' * 43}"}, route_id))
    for index, (conversation, headers, invalid_id) in enumerate(invalid):
        response = _submit(client, f"{prefix}-denied-{index}", headers, conversation_id=conversation,
                           context={"route_request_id": invalid_id})
        assert response.status_code == 403 and response.json()["error"]["code"] == "FORBIDDEN"

    allowed = _submit(client, prefix + "-allowed", access, conversation_id=run["conversation_id"],
                      context={"route_request_id": route_id})
    assert allowed.status_code == 202
    with db.begin() as conn:
        conn.execute(text("""
            UPDATE public.assistant_runs SET purged_at = now(), message = NULL, answer = NULL WHERE run_id = :id
        """), {"id": run["run_id"]})
    latest = {} if logged_in else {"X-Run-Access-Token": allowed.json()["run_access_token"]}
    purged = _submit(client, prefix + "-purged", {**access, **latest}, conversation_id=run["conversation_id"],
                     context={"route_request_id": route_id})
    assert purged.status_code == 403 and purged.json()["error"]["code"] == "FORBIDDEN"
