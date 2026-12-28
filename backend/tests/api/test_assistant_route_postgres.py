"""A06, A04 and A05 against PostgreSQL with offline route providers."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Barrier, Event

import pytest
from redis import Redis
from sqlalchemy import text

from api.auth.tokens import hash_password
from api.jobs.assistant_queue import PostgresAssistantQueue
from api.jobs.assistant_runner import AgentResult, ScopedSupervisorRunner
from api.repositories.route_store import RouteStore
from api.services import account_deletion, assistant, assistant_internal, real_routes
from api.services.assistant_destination import DESTINATION_TTL_SECONDS, destination_key
from tests.routes.test_p18_route_store_db import festival_id, route_engine
from tests.routes.test_p9_real_routes import Clock, FakeProvider, FakeQuota

from .test_assistant_internal_route import (
    QUERY, RETURN_ROUTE, TEST_INTERNAL_TOKEN, TEST_ROUTE_SECRET, FakeRedis, _internal_headers,
)
from .test_assistant_postgres import database
from .test_my_account import ME, PASSWORD

pytestmark = pytest.mark.db


@pytest.fixture
def route_flow(database, festival_id, monkeypatch, request):
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_STORE", "db")
    monkeypatch.setenv("ROUTE_KEY_SECRET", TEST_ROUTE_SECRET)
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_PER_MIN", "20")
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
        assert kakao.queries == []
        assert kakao.searches == getattr(request, 'param', [])


def _submit(client, request_id, headers=None, **fields):
    return client.post(
        QUERY, headers=headers, json={"request_id": request_id, "message": "귀가 경로 알려줘", **fields},
    )


def _claim_route_run(client, festival_id, request_id, owner=None):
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
    return queue, claim, run, headers, body


def _register(client, festival_id, request_id, owner=None):
    queue, claim, run, headers, body = _claim_route_run(client, festival_id, request_id, owner)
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


@pytest.mark.parametrize("bare_reply", [False, True], ids=["route-sentence", "station-reply"])
def test_inferred_destination_and_kakao_sync_festival_postgres(
    client, database, festival_id, monkeypatch, caplog, bare_reply,
):
    db, _, (owner, other), prefix = database
    monkeypatch.setenv('FESTIVAL_DATA', 'db')
    monkeypatch.setenv('ROUTE_PROVIDER', 'real')
    monkeypatch.setenv('ROUTE_STORE', 'db')
    monkeypatch.setenv('ROUTE_KEY_SECRET', TEST_ROUTE_SECRET)
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    monkeypatch.setenv('ASSISTANT_INTERNAL_API_BASE', 'http://testserver/api/v1')
    monkeypatch.setenv('ASSISTANT_RAG_ENABLED', 'false')
    monkeypatch.setenv('REDIS_URL', 'redis://localhost:56396/0')
    redis = FakeRedis()
    monkeypatch.setattr(Redis, 'from_url', lambda *_args, **_kwargs: redis)
    clock = Clock(datetime.now(timezone.utc))
    kakao = FakeProvider('kakao', clock)
    service = real_routes.RealRouteService(
        tmap=lambda: FakeProvider('tmap', clock, error='temporary'), kakao=lambda: kakao,
        quota=FakeQuota(), now=lambda: clock.now, store=RouteStore(),
    )
    monkeypatch.setattr(real_routes, 'get_service', lambda: service)
    monkeypatch.setattr(real_routes, '_PUBLIC_CROWD_PRELOAD_READY', True)

    def transport(request, _timeout):
        assert request.full_url.startswith('http://testserver' + RETURN_ROUTE)
        reply = client.request(request.get_method(), request.full_url, content=request.data,
                               headers=dict(request.header_items()))
        payload = reply.json()
        assert reply.status_code == 200
        if request.get_method() == 'POST':
            assert payload['provider'] == 'kakao'
        else:
            assert payload['error']['code'] == 'ROUTE_SECONDARY_SYNC_ONLY'
        return reply.status_code, dict(reply.headers), payload

    runner = ScopedSupervisorRunner(None, transport=transport)
    queue = PostgresAssistantQueue()
    destination = '서울역'
    if bare_reply:
        guide = _submit(client, f'{prefix}-guide', owner, context={'festival_id': festival_id})
        assert guide.status_code == 202
        guide_run = guide.json()
        guide_claim = queue.claim()
        assert guide_claim.run_id == guide_run['run_id']
        guidance = runner.run(queue.load(guide_claim), lambda _node: None)
        queue.finish(guide_claim, guidance)
        assert client.get(guide_run['status_url'], headers=owner).json()['answer'] == (
            "돌아갈 목적지를 알려주세요. '서울역까지'처럼 적어 주세요."
        )
        assert kakao.queries == []
        message, redacted = destination, '목적지까지'
        turn_fields = {'conversation_id': guide_run['conversation_id']}
    else:
        message, redacted = f'{destination}까지 가는 길 알려줘', '목적지까지 가는 길 알려줘'
        turn_fields = {'context': {'festival_id': festival_id}}

    response = _submit(client, prefix, owner, message=message, **turn_fields)
    assert response.status_code == 202
    accepted = response.json()
    if bare_reply:
        assert accepted['conversation_id'] == guide_run['conversation_id']
    assert accepted['inferred_destination'] == destination
    assert destination not in accepted['status_url'] + accepted['events_url']
    claim = queue.claim()
    assert claim.run_id == accepted['run_id']
    job = queue.load(claim)
    assert job.query.message == redacted
    assert job.query.context.festival_id == festival_id
    assert job.query.context.destination.query == destination

    result = runner.run(job, lambda _node: None)
    assert result.route_request_id is not None
    queue.finish(claim, result)
    assert destination_key(claim.run_id) not in redis.values
    completed = client.get(accepted['status_url'], headers=owner).json()
    assert completed['route_festival_id'] == festival_id
    assert completed['route']['status'] == 'ready'
    assert completed['route']['requery_available'] is False
    assert completed['route_access_token'] is None
    assert completed['route_request_id'] == result.route_request_id
    assert completed['answer'] == assistant.ROUTE_ANSWER
    assert 'inferred_destination' not in completed
    assert destination not in json.dumps(completed, ensure_ascii=False)
    sse = client.get(accepted['events_url'], headers=owner).text
    assert 'event: done' in sse and destination not in sse
    assert destination not in caplog.text
    forbidden = client.get(accepted['status_url'], headers=other)
    assert forbidden.status_code == 403 and forbidden.json().get('route_festival_id') is None
    replay = _submit(client, prefix, owner, message=message, **turn_fields).json()
    assert replay['run_id'] == claim.run_id and replay['inferred_destination'] == destination
    assert destination_key(claim.run_id) not in redis.values
    tokens = []
    for turn, question in enumerate(('아까 경로 다시 알려줘', '이 축제 입장료 얼마야?'), start=2):
        followup = _submit(
            client, f'{prefix}-{turn}', owner, message=question,
            conversation_id=accepted['conversation_id'],
            context={'route_request_id': result.route_request_id},
        )
        assert followup.status_code == 202
        next_run = followup.json()
        next_claim = queue.claim()
        assert next_claim.run_id == next_run['run_id']
        if turn == 2:
            next_result = runner.run(queue.load(next_claim), lambda _node: None)
        else:
            next_result = AgentResult(answer='입장료는 무료예요.')
        queue.finish(next_claim, next_result)
        response = client.get(next_run['status_url'], headers=owner)
        assert response.status_code == 200
        later = response.json()
        assert later['run_status'] == 'succeeded'
        assert later['route'] == {'status': 'failed', 'code': 'ROUTE_SECONDARY_SYNC_ONLY', 'retry_after_s': None}
        assert later['route_request_id'] == result.route_request_id
        assert later['route_festival_id'] == festival_id
        if turn == 2:
            assert '새 귀가 경로' in later['answer']
        else:
            assert later['answer'] == next_result.answer
        tokens.append(later['route_access_token'])

    assert len(kakao.queries) == 1
    assert tokens == [None, None]
    with db.begin() as conn:
        stored = conn.execute(text('''
            SELECT to_jsonb(a), to_jsonb(r), rs.route_request_id
              FROM public.assistant_runs a JOIN public.route_requests r USING (run_id)
              LEFT JOIN public.route_results rs ON rs.route_request_id = r.route_request_id
             WHERE a.run_id = :run_id
        '''), {'run_id': claim.run_id}).one()
    assert stored[2] is None
    assert destination not in json.dumps(stored[:2], ensure_ascii=False)


def test_station_reply_without_festival_asks_for_departure_postgres(client, database, monkeypatch):
    db, _, (owner, _), prefix = database
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    monkeypatch.setenv('ASSISTANT_RAG_ENABLED', 'false')
    monkeypatch.setenv('REDIS_URL', 'redis://localhost:56396/0')
    redis = FakeRedis()
    monkeypatch.setattr(Redis, 'from_url', lambda *_args, **_kwargs: redis)

    response = _submit(client, prefix, owner, message='서울역')
    assert response.status_code == 202
    accepted = response.json()
    assert accepted['inferred_destination'] == '서울역'
    queue = PostgresAssistantQueue()
    claim = queue.claim()
    assert claim.run_id == accepted['run_id']
    job = queue.load(claim)
    assert job.query.message == '목적지까지'
    assert job.query.context.festival_id is None

    def unexpected_tool(*args):
        pytest.fail('출발 축제가 없는 역 단독 입력에서 도구를 호출했습니다.')

    result = ScopedSupervisorRunner(None, transport=unexpected_tool).run(job, lambda _node: None)
    queue.finish(claim, result)
    completed = client.get(accepted['status_url'], headers=owner).json()
    assert completed['run_status'] == 'succeeded'
    assert completed['answer'] == '어느 축제인지 선택해 주세요.'
    assert completed['used_tools'] == []
    assert completed['route_request_id'] is None
    assert destination_key(claim.run_id) not in redis.values
    with db.begin() as conn:
        stored = conn.execute(text('''
            SELECT to_jsonb(a) FROM public.assistant_runs a WHERE a.run_id = :run_id
        '''), {'run_id': claim.run_id}).scalar_one()
    assert '서울역' not in json.dumps(stored, ensure_ascii=False)


def test_a06_postgres_route_registration_retry_followup_and_status(
    client, database, festival_id, route_flow, monkeypatch,
):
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
    with monkeypatch.context() as worker_env:
        for key in ("ROUTE_PROVIDER", "ROUTE_STORE", "ROUTE_KEY_SECRET", assistant_internal.INTERNAL_TOKEN_ENV):
            worker_env.delenv(key)
        retried_context = queue.load(retry).query.context
    assert retried_context.destination is None and retried_context.route_request_id == route_id
    replay = client.post(RETURN_ROUTE, headers=internal, json={
        **body, "request_id": "retry-worker-key", "travel_mode": "transit",
        "destination": {key: value for key, value in body["destination"].items() if key != "type"},
    })
    assert replay.status_code == 202 and replay.json() == route
    conflict = client.post(RETURN_ROUTE, headers=internal, json={**body, "travel_mode": "walk"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    queue.finish(retry, AgentResult(answer="모델이 만든 정류장 안내", route_request_id=route_id))
    pending = client.get(run["status_url"], headers=owner).json()
    assert pending["run_status"] == "succeeded"
    assert pending["route"] == {"status": "pending", "code": None, "retry_after_s": 2}
    assert pending["route_festival_id"] == festival_id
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
    assert ready["route_festival_id"] == festival_id
    assert ready["answer"] == assistant.ROUTE_ANSWER
    assert len(tmap.queries) == 1
    with db.begin() as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.route_requests WHERE run_id = :id"), {"id": run_id}) == 1
        conn.execute(text("UPDATE public.route_results SET queried_at = now() - interval '25 hours' WHERE route_request_id = :id"),
                     {"id": route_id})
    result_expired = client.get(run["status_url"], headers=owner).json()
    assert result_expired["route"] == {"status": "failed", "code": "ROUTE_RESULT_EXPIRED", "retry_after_s": None}
    assert result_expired["answer"] == assistant.ROUTE_EXPIRED_ANSWER
    assert result_expired["route_access_token"] == route_token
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
    assert status["answer"] == assistant.ROUTE_EXPIRED_ANSWER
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
    cross_identity = {} if logged_in else other
    cross_conversation = _submit(client, prefix + "-cross", cross_identity).json()
    cross_access = (
        {"X-Run-Access-Token": cross_conversation["run_access_token"]} if logged_in else cross_identity
    )
    invalid.append((cross_conversation["conversation_id"], cross_access, route_id))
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


def test_a04_postgres_same_run_concurrent_registration(client, database, festival_id, route_flow, monkeypatch):
    db, _, (owner, _), prefix = database
    tmap, _ = route_flow
    _, _, run, internal, body = _claim_route_run(client, festival_id, prefix, owner)
    barrier = Barrier(2)
    register = RouteStore.register

    def register_together(store, values):
        barrier.wait(timeout=5)
        return register(store, values)

    monkeypatch.setattr(RouteStore, "register", register_together)
    with ThreadPoolExecutor(max_workers=2) as threads:
        requests = [
            threads.submit(client.post, RETURN_ROUTE, headers=internal, json={**body, "request_id": f"concurrent-{i}"})
            for i in range(2)
        ]
        first, second = (request.result(timeout=10) for request in requests)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    route = first.json()
    with db.connect() as conn:
        ids = conn.scalars(text("""
            SELECT route_request_id FROM public.route_requests WHERE run_id = :id AND direction = 'return'
        """), {"id": run["run_id"]}).all()
    assert ids == [route["route_request_id"]]
    tmap.gate.set()
    _wait_ready(client, route, internal)
    assert len(tmap.queries) == 1


def test_a06_postgres_rejects_visit_even_with_a_route_token(client, database, festival_id, route_flow):
    _, _, (owner, _), prefix = database
    visit = client.post("/api/v1/routes/visit", json={
        "request_id": prefix + "-visit", "festival_id": festival_id,
        "origin": {"lat": 37.12, "lng": 127.12},
    })
    assert visit.status_code == 202
    route = visit.json()
    headers = {**owner, "X-Route-Access-Token": route["route_access_token"]}
    denied = _submit(client, prefix, headers, context={"route_request_id": route["route_request_id"]})
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "FORBIDDEN"
    route_flow[0].gate.set()
    _wait_ready(client, route, headers)


def test_a06_postgres_route_token_does_not_extend_conversation_ownership(client, database, festival_id, route_flow):
    db, _, (owner, _), prefix = database
    tmap, _ = route_flow
    queue, claim, origin, route, internal, _ = _register(client, festival_id, prefix, owner)
    tmap.gate.set()
    _wait_ready(client, route, internal)
    route_id = route["route_request_id"]
    queue.finish(claim, AgentResult(answer="귀가 안내", route_request_id=route_id))
    route_token = client.get(origin["status_url"], headers=owner).json()["route_access_token"]
    assert route_token

    body = {"context": {"route_request_id": route_id}}
    adopted = _submit(client, prefix + "-adopted", {**owner, "X-Route-Access-Token": route_token}, **body)
    assert adopted.status_code == 202
    other_conversation = adopted.json()["conversation_id"]
    retry = _submit(client, prefix + "-refused", owner, conversation_id=other_conversation, **body)
    assert retry.status_code == 403 and retry.json()["error"]["code"] == "FORBIDDEN"
    followup = _submit(client, prefix + "-allowed", owner, conversation_id=origin["conversation_id"], **body)
    assert followup.status_code == 202
    with db.connect() as conn:
        assert conn.scalar(text("SELECT run_id FROM public.route_requests WHERE route_request_id = :id"),
                           {"id": route_id}) == origin["run_id"]


@pytest.mark.parametrize('route_flow', [['용산역']], indirect=True)
@pytest.mark.parametrize('with_route_token', [False, True])
def test_a06_postgres_new_sentence_replaces_inherited_route(client, database, festival_id, route_flow,
                                                         monkeypatch, with_route_token):
    db, _, (owner, other), prefix = database
    tmap, _ = route_flow
    queue, claim, origin, old_route, internal, _ = _register(client, festival_id, prefix, owner)
    old_id = old_route['route_request_id']
    tmap.gate.set()
    _wait_ready(client, old_route, internal)
    queue.finish(claim, AgentResult(answer='귀가 안내', route_request_id=old_id))
    token = client.get(origin['status_url'], headers=owner).json()['route_access_token']
    assert token
    headers = {**owner, **({'X-Route-Access-Token': token} if with_route_token else {})}
    fields = {'conversation_id': origin['conversation_id'],
              'context': {'route_request_id': old_id, 'festival_id': festival_id}}
    key = prefix + '-replace'
    accepted_response = _submit(client, key, headers, message='용산역으로 가는 길', **fields)
    assert accepted_response.status_code == 202
    accepted = accepted_response.json()
    assert accepted['inferred_destination'] == '용산역'
    assert _submit(client, key, headers, message='용산역으로 가는 길', **fields).json() == accepted
    assert _submit(client, key, headers, message='수원역으로 가는 길', **fields).status_code == 409
    assert _submit(client, key, other, message='용산역으로 가는 길', **fields).status_code == 403
    assert _submit(client, prefix + '-wrong-conversation', {**other, 'X-Route-Access-Token': token},
                   message='용산역으로 가는 길', **fields).status_code == 403

    claim = queue.claim()
    assert claim.run_id == accepted['run_id']
    job = queue.load(claim)
    assert job.query.context.route_request_id is None
    assert job.query.context.destination.query == '용산역'
    assert job.query.message == '목적지로 가는 길'
    monkeypatch.setenv('ASSISTANT_INTERNAL_API_BASE', 'http://testserver/api/v1')

    def new_route_transport(request, _timeout):
        assert request.get_method() == 'POST' and request.full_url == f'http://testserver{RETURN_ROUTE}'
        assert json.loads(request.data)['destination']['query'] == '용산역'
        reply = client.post(request.full_url, content=request.data, headers=dict(request.header_items()))
        assert reply.status_code in {200, 202}
        return reply.status_code, dict(reply.headers), reply.json()

    result = ScopedSupervisorRunner(None, transport=new_route_transport).run(job, lambda _node: None)
    assert result.route_request_id and result.route_request_id != old_id
    queue.finish(claim, result)
    completed = client.get(accepted['status_url'], headers=owner).json()
    assert completed['route_request_id'] == result.route_request_id
    assert '용산역' not in json.dumps(completed, ensure_ascii=False)
    with db.connect() as conn:
        assert conn.scalar(text('SELECT run_id FROM public.route_requests WHERE route_request_id = :id'),
                           {'id': old_id}) == origin['run_id']

    followup = _submit(client, prefix + '-repeat', headers, message='아까 경로 다시 알려줘', **fields)
    assert followup.status_code == 202 and followup.json()['inferred_destination'] is None
    assert _submit(client, prefix + '-repeat-forbidden', other, message='아까 경로 다시 알려줘', **fields).status_code == 403
    claim = queue.claim()
    assert claim.run_id == followup.json()['run_id']

    def transport(request, _timeout):
        assert request.get_method() == 'GET' and request.full_url == f'http://testserver{RETURN_ROUTE}/{old_id}'
        reply = client.get(request.full_url, headers=dict(request.header_items()))
        assert reply.status_code == 200
        return reply.status_code, dict(reply.headers), reply.json()

    result = ScopedSupervisorRunner(None, transport=transport).run(queue.load(claim), lambda _node: None)
    assert result.route_request_id == old_id
    queue.finish(claim, result)


@pytest.mark.parametrize("failed", [False, True])
def test_a06_postgres_finish_links_registered_route_without_agent_id(client, database, festival_id, route_flow, failed):
    db, _, (owner, _), prefix = database
    tmap, _ = route_flow
    queue, claim, run, route, internal, _ = _register(client, festival_id, prefix, owner)
    assert tmap.entered.wait(3)
    route_id = route["route_request_id"]
    queue.finish(claim, AgentResult(answer="을지로입구역에서 내려 100m 걸으세요.",
                                    error_code="AI_AGENT_FAILED" if failed else None))
    expected = None if failed else assistant.ROUTE_PENDING_ANSWER
    with db.connect() as conn:
        stored = conn.execute(text("""
            SELECT route_request_id, answer FROM public.assistant_runs WHERE run_id = :id
        """), {"id": run["run_id"]}).one()
        assert stored == (route_id, expected)
    payload = client.get(run["status_url"], headers=owner).json()
    assert payload["run_status"] == ("failed" if failed else "succeeded")
    assert payload["answer"] == expected
    assert payload["route_request_id"] == route_id and payload["route"]["status"] == "pending"
    assert payload["route_access_token"]
    tmap.gate.set()
    if not failed:
        followup = _submit(client, prefix + "-next", owner, conversation_id=run["conversation_id"],
                           context={"route_request_id": route_id})
        assert followup.status_code == 202
        job = queue.claim()
        assert job.run_id == followup.json()["run_id"]
        assert queue.load(job).history == (("귀가 경로 알려줘", expected),)
        _wait_ready(client, route, _internal_headers(job.run_id, run["conversation_id"]))
        queue.finish(job, AgentResult(answer="시설 안내입니다. 연락처는 010-1234-5678"))
        next_payload = client.get(followup.json()["status_url"], headers=owner).json()
        assert next_payload["route"]["status"] == "ready"
        assert next_payload["answer"] == assistant.mask_private_text("시설 안내입니다. 연락처는 010-1234-5678")
    else:
        _wait_ready(client, route, {"X-Route-Access-Token": payload["route_access_token"]})


def test_a80_postgres_deletes_only_purged_run_destinations_after_commit(client, database, route_flow, monkeypatch):
    db, (user_id, _), (owner, other), prefix = database
    _, redis = route_flow
    with db.begin() as conn:
        conn.execute(text("UPDATE public.users SET password_hash = :password WHERE user_id = :id"),
                     {"id": user_id, "password": hash_password(PASSWORD)})
    context = {"destination": {"query": "서울역"}}
    owned = [_submit(client, prefix + f"-owned-{i}", owner, context=context) for i in range(2)]
    unowned = _submit(client, prefix + "-unowned", other, context=context)
    assert all(response.status_code == 202 for response in [*owned, unowned])
    pairs = {destination_key(response.json()["run_id"]): response.json()["run_id"] for response in owned}
    other_key = destination_key(unowned.json()["run_id"])
    assert set(redis.values) == pairs.keys() | {other_key}

    service_session = account_deletion.service_db_session

    @contextmanager
    def fail_commit():
        with service_session() as session:
            yield session
            raise RuntimeError("Synthetic transaction failure")

    with monkeypatch.context() as rollback:
        rollback.setattr(account_deletion, "service_db_session", fail_commit)
        assert client.request("DELETE", ME, headers=owner, json={"password": PASSWORD}).status_code == 500
    assert not redis.deleted
    assert set(redis.values) == pairs.keys() | {other_key}

    delete = redis.delete

    def delete_after_commit(key):
        with db.connect() as conn:
            assert conn.scalar(text("SELECT purged_at FROM public.assistant_runs WHERE run_id = :id"),
                               {"id": pairs[key]}) is not None
        return delete(key)

    monkeypatch.setattr(redis, "delete", delete_after_commit)
    assert client.request("DELETE", ME, headers=owner, json={"password": PASSWORD}).status_code == 204
    assert set(redis.deleted) == pairs.keys()
    assert set(redis.values) == {other_key}
