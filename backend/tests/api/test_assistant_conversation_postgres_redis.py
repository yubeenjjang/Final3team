"""W26: real disposable PostgreSQL queue + local Redis, with a fixed result.

Requires TEST_DB_URL, TEST_DB_APP_URL and W26_TEST_REDIS_URL. The Redis URL
must point at the dedicated localhost test container on port 56379.
"""

from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, text
from sqlalchemy.engine import make_url

from agents.conversation_memory import ConversationMemoryStore, TTL_SECONDS
from api.errors import ApiError
from api.ingestion.db import create_ingestion_engine
from api.jobs.assistant_queue import PostgresAssistantQueue
from api.jobs.assistant_runner import AgentResult, UsedTool
from api.schemas.assistant import AssistantRequest
from api.services.assistant import RunAccess
from shared.db import session as sessions


pytestmark = pytest.mark.db
FESTIVAL_A = "fst_123456"
FESTIVAL_B = "fst_654321"
LOCAL_REDIS = "redis://127.0.0.1:56379/0"


def test_registered_conversation_carries_selection_and_rejects_other_owner(monkeypatch):
    redis_url = os.environ.get("W26_TEST_REDIS_URL")
    if redis_url != LOCAL_REDIS:
        pytest.skip("W26_TEST_REDIS_URL must point to disposable localhost Redis")

    url = make_url(os.environ["TEST_DB_URL"]).set(drivername="postgresql+psycopg")
    assert url.host in {"127.0.0.1", "localhost"} and url.port == 55433
    assert url.database == "noldaga_test"
    engine = create_ingestion_engine(url)

    @event.listens_for(engine, "begin")
    def set_service_role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE noldaga_service")

    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", "w26-disposable-test-secret-value-123456")
    monkeypatch.setenv("REDIS_URL", LOCAL_REDIS)
    users = (uuid4(), uuid4())
    queue = PostgresAssistantQueue()
    redis = Redis.from_url(LOCAL_REDIS, socket_connect_timeout=1, socket_timeout=1)
    conversation_id = None
    name_conversation_id = None

    def submit(user_id, festival_id=None):
        query = AssistantRequest.model_validate({
            "request_id": str(uuid4()), "message": "축제 정보 알려 주세요",
            "conversation_id": conversation_id,
            "context": {"festival_id": festival_id},
        })
        return queue.enqueue(query, query.model_dump(mode="json"), RunAccess(user_id))

    def consume(expected_festival_id):
        claim = queue.claim()
        assert claim is not None and claim.attempt == 1
        job = queue.load(claim)
        assert job is not None
        assert job.query.context.festival_id == expected_festival_id
        queue.finish(claim, AgentResult(answer="확인했습니다."))
        return claim

    try:
        redis.ping()
        with engine.begin() as db:
            for user_id in users:
                db.execute(text("""
                    INSERT INTO public.users (user_id, email, password_hash)
                    VALUES (:id, :email, '!')
                """), {"id": user_id, "email": f"{user_id}@example.test"})

        first = submit(users[0], FESTIVAL_A)
        conversation_id = first["conversation_id"]
        consume(FESTIVAL_A)
        store = ConversationMemoryStore(redis)
        assert store.load(conversation_id).festival_id == FESTIVAL_A

        with pytest.raises(ApiError) as forbidden:
            submit(users[1])
        assert forbidden.value.status == 403
        assert store.load(conversation_id).festival_id == FESTIVAL_A

        follow_up = submit(users[0])
        assert follow_up["conversation_id"] == conversation_id
        consume(FESTIVAL_A)

        changed = submit(users[0], FESTIVAL_B)
        assert changed["conversation_id"] == conversation_id
        # A later follow-up must wait while the selection-changing run is active.
        overlapping_follow_up = submit(users[0])
        changing_claim = queue.claim()
        assert changing_claim is not None and changing_claim.run_id == changed["run_id"]
        assert queue.claim() is None
        changing_job = queue.load(changing_claim)
        assert changing_job.query.context.festival_id == FESTIVAL_B
        queue.finish(changing_claim, AgentResult(answer="확인했습니다."))
        follow_up_claim = queue.claim()
        assert follow_up_claim is not None and follow_up_claim.run_id == overlapping_follow_up["run_id"]
        assert queue.load(follow_up_claim).query.context.festival_id == FESTIVAL_B
        queue.finish(follow_up_claim, AgentResult(answer="확인했습니다."))
        assert store.load(conversation_id).festival_id == FESTIVAL_B
        consume_id = submit(users[0])["conversation_id"]
        assert consume_id == conversation_id
        consume(FESTIVAL_B)

        # A separate conversation can remember one exact, real search result
        # only after the agent has returned a successful answer.
        name_query = AssistantRequest.model_validate({
            "request_id": str(uuid4()), "message": "시험 축제 날씨 알려 주세요",
        })
        name_run = queue.enqueue(name_query, name_query.model_dump(mode="json"), RunAccess(users[0]))
        name_conversation_id = name_run["conversation_id"]
        name_claim = queue.claim()
        assert name_claim is not None and name_claim.run_id == name_run["run_id"]
        assert queue.load(name_claim).query.context.festival_id is None
        queue.finish(name_claim, AgentResult(
            answer="시험 축제 날씨입니다.", selected_festival_id=FESTIVAL_A,
            used_tools=[UsedTool(tool="search_festivals", ok=True)],
        ))
        assert store.load(name_conversation_id).festival_id == FESTIVAL_A
        follow_query = AssistantRequest.model_validate({
            "request_id": str(uuid4()), "conversation_id": name_conversation_id,
            "message": "그 축제 혼잡도는 어때요?",
        })
        follow_run = queue.enqueue(follow_query, follow_query.model_dump(mode="json"), RunAccess(users[0]))
        follow_claim = queue.claim()
        assert follow_claim is not None and follow_claim.run_id == follow_run["run_id"]
        assert queue.load(follow_claim).query.context.festival_id == FESTIVAL_A
        queue.finish(follow_claim, AgentResult(answer="혼잡도를 확인했습니다."))

        # Redis client creation can fail before any GET. An explicit request
        # still reaches the agent; no cached selection is assumed.
        submit(users[0], FESTIVAL_B)
        def unavailable(*_args, **_kwargs):
            raise RedisConnectionError("test unavailable")

        with monkeypatch.context() as broken_redis:
            broken_redis.setattr(Redis, "from_url", unavailable)
            claim = queue.claim()
            assert claim is not None
            without_redis = queue.load(claim)
            assert without_redis.query.context.festival_id == FESTIVAL_B
        queue.finish(claim, AgentResult(answer="확인했습니다."))

        key = store._key(conversation_id)
        stored = json.loads(redis.get(key))
        assert set(stored) == {"festival_id", "context", "capability_flags"}
        assert 0 < redis.ttl(key) <= TTL_SECONDS
    finally:
        if conversation_id:
            redis.delete(ConversationMemoryStore._key(conversation_id))
        if name_conversation_id:
            redis.delete(ConversationMemoryStore._key(name_conversation_id))
        redis.close()
        engine.dispose()
