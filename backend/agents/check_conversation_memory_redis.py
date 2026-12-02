"""Exercise A06 queue hydration with disposable local Redis and fake DB rows.

Run from backend/: python -m agents.check_conversation_memory_redis
No service database, chatbot model, or real conversation is touched.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from redis import Redis

from agents.conversation_memory import ConversationMemoryStore, TTL_SECONDS
from api.jobs.assistant_queue import Claim, PostgresAssistantQueue


FESTIVAL_A = "fst_123456"
FESTIVAL_B = "fst_654321"
REDIS_URL = "redis://127.0.0.1:56379/0"


class _Rows:
    def __init__(self, row: dict):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


class _Db:
    def __init__(self, row: dict):
        self.row = row

    def execute(self, _query, _params):
        return _Rows(self.row)


def _load(conversation_id: str, explicit_id: str | None, *, attempt: int = 1):
    row = {
        "request_id": str(uuid4()), "conversation_id": conversation_id,
        "message": "이 축제 정보 알려 주세요", "execution_context": {
            "festival_id": explicit_id, "route_request_id": None,
        }, "queued_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }

    @contextmanager
    def fake_transaction():
        yield _Db(row)

    with patch("api.jobs.assistant_queue.transaction", fake_transaction):
        return PostgresAssistantQueue().load(Claim("run_123456", attempt, 30.0))


def main() -> None:
    if os.environ.get("REDIS_URL") != REDIS_URL:
        raise SystemExit(f"Use only disposable local Redis: REDIS_URL={REDIS_URL}")
    redis = Redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
    conversation_id = "cv_" + uuid4().hex[:20]
    store = ConversationMemoryStore(redis)
    key = store._key(conversation_id)
    try:
        redis.ping()
        first = _load(conversation_id, FESTIVAL_A)
        follow_up = _load(conversation_id, None)
        changed = _load(conversation_id, FESTIVAL_B)
        after_change = _load(conversation_id, None)
        old_retry = _load(conversation_id, FESTIVAL_A, attempt=2)
        stored = store.load(conversation_id)
        ttl = redis.ttl(key)
        received = [job.query.context.festival_id for job in
                    (first, follow_up, changed, after_change, old_retry)]
        passed = (
            received == [FESTIVAL_A, FESTIVAL_A, FESTIVAL_B, FESTIVAL_B, FESTIVAL_A]
            and stored.festival_id == FESTIVAL_B
            and stored.context == {} and stored.capability_flags == {}
            and 0 < ttl <= TTL_SECONDS
        )
        print(json.dumps({
            "scenario": "W26_a06_queue_local_redis", "passed": passed,
            "first": received[0], "follow_up": received[1],
            "changed": received[2], "after_change": received[3],
            "old_retry_effective": received[4], "stored_after_retry": stored.festival_id,
            "stored_fields": ["festival_id", "context", "capability_flags"],
            "ttl_seconds": ttl, "service_db_used": False, "model_used": False,
        }, ensure_ascii=False, indent=2))
        if not passed:
            raise SystemExit(1)
    finally:
        redis.delete(key)
        redis.close()


if __name__ == "__main__":
    main()
