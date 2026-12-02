"""W26 Redis setup failure must not discard an explicit A06 festival choice."""

from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from api.jobs.assistant_queue import Claim, PostgresAssistantQueue


class _Result:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row

    def all(self):
        return []


class _Db:
    def __init__(self, row):
        self.row = row

    def execute(self, *_):
        return _Result(self.row)


@pytest.mark.parametrize("festival_id", ["fst_123456", None])
def test_redis_setup_failure_preserves_only_explicit_context(monkeypatch, festival_id):
    row = {
        "request_id": "test-request-123", "conversation_id": "cv_123456",
        "message": "축제 안내", "execution_context": {"festival_id": festival_id},
        "queued_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }

    @contextmanager
    def transaction():
        yield _Db(row)

    def unavailable(*_args, **_kwargs):
        raise RedisConnectionError("test unavailable")

    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr("api.jobs.assistant_queue.transaction", transaction)
    monkeypatch.setattr(Redis, "from_url", unavailable)

    job = PostgresAssistantQueue().load(Claim("run_123456", 1, 30))
    assert job is not None
    assert job.query.context.festival_id == festival_id
