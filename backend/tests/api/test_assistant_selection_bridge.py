"""A verified name search may become the next turn's selected festival."""

from contextlib import contextmanager

import pytest

from agents.conversation_memory import ConversationMemoryStore
from api.jobs import assistant_queue
from api.jobs.assistant_queue import Claim, PostgresAssistantQueue
from api.jobs.assistant_runner import AgentResult, UsedTool


class _Redis:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, *, ex):
        self.values[key] = value

    def close(self):
        pass


class _Result:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


class _Db:
    def __init__(self, row):
        self.row = row

    def execute(self, statement, _params):
        if "FROM public.route_requests" in str(statement):
            return _Result(None)
        return _Result(self.row)


@pytest.mark.parametrize("status,explicit,mock,tool_ok,selected,expected", [
    ("succeeded", None, False, True, "fst_654321", "fst_654321"),
    ("succeeded", None, False, True, None, "fst_123456"),
    ("succeeded", None, True, True, "fst_654321", "fst_123456"),
    ("succeeded", None, False, False, "fst_654321", "fst_123456"),
    ("failed", None, False, True, "fst_654321", "fst_123456"),
    ("succeeded", "fst_123456", False, True, "fst_654321", "fst_123456"),
])
def test_finish_stores_only_verified_real_auto_selection(
    monkeypatch, status, explicit, mock, tool_ok, selected, expected,
):
    redis = _Redis()
    store = ConversationMemoryStore(redis)
    conversation_id = "cv_123456"
    from agents.conversation_memory import ConversationMemory
    store.save(conversation_id, ConversationMemory("fst_123456", {"status": "ongoing"}))
    row = {"conversation_id": conversation_id, "run_status": status,
           "execution_context": {"festival_id": explicit}}

    @contextmanager
    def transaction():
        yield _Db(row)

    monkeypatch.setattr(assistant_queue, "transaction", transaction)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr("redis.Redis.from_url", lambda *_args, **_kwargs: redis)
    result = AgentResult(answer="축제 정보입니다.", selected_festival_id=selected, is_mock=mock,
                         used_tools=[UsedTool(tool="search_festivals", ok=tool_ok)])
    PostgresAssistantQueue().finish(Claim("run_123456", 1, 30), result)
    stored = store.load(conversation_id)
    assert stored.festival_id == expected
    assert stored.context == ({} if expected == "fst_654321" else {"status": "ongoing"})


def test_weather_tool_and_selected_id_are_validated():
    assert UsedTool(tool="get_weather", ok=True).tool == "get_weather"
    with pytest.raises(ValueError):
        AgentResult(answer="축제 정보입니다.", selected_festival_id="bad-id")
