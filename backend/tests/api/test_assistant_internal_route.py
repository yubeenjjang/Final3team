"""Offline tests for worker internal auth, run ownership, route linking, and Redis destination lifecycle."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from api.errors import ApiError
from api.jobs import assistant_queue
from api.jobs.assistant_queue import Claim, PostgresAssistantQueue, TOTAL_SECONDS
from api.jobs.assistant_runner import AgentResult
from api.mocks import store as mock_store
from api.providers.route_base import ProviderResult
from api.repositories import assistant as assistant_repo
from api.repositories.route_store import TOKEN_TTL, RouteStore, token_hash
from api.schemas.assistant import AssistantRequest
from api.schemas.routes import PlaceEndpoint
from api.services import assistant, assistant_destination, assistant_internal, real_routes
from api.services.assistant_destination import (
    DESTINATION_TTL_SECONDS,
    AssistantDestinationStore,
    destination_key,
)

from .test_my_account import register_and_login

QUERY = "/api/v1/assistant/query"
RETURN_ROUTE = "/api/v1/routes/return"
TEST_INTERNAL_TOKEN = "test-assistant-internal-api-token-value"
TEST_ASSISTANT_SECRET = "test-assistant-token-secret-value-123456"
TEST_ROUTE_SECRET = "test-route-key-secret-value-123456"


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.deleted: list[str] = []

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str, *, ex: int, nx: bool = False) -> bool:
        if nx and key in self.values:
            return False
        self.values[key] = value
        self.ttls[key] = ex
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            self.deleted.append(key)
            if key in self.values:
                del self.values[key]
                removed += 1
        return removed

    def close(self) -> None:
        pass


class _MappingResult:
    def __init__(self, row=None, rows=None) -> None:
        self._row = row
        self._rows = list(rows or [])

    def mappings(self) -> "_MappingResult":
        return self

    def scalars(self) -> "_MappingResult":
        return self

    def one_or_none(self):
        return self._row

    def scalar_one_or_none(self):
        return self._row

    def all(self):
        return list(self._rows)


def _internal_headers(run_id: str, conversation_id: str, token: str = TEST_INTERNAL_TOKEN) -> dict[str, str]:
    return {
        assistant_internal.INTERNAL_TOKEN_HEADER: token,
        assistant_internal.RUN_ID_HEADER: run_id,
        assistant_internal.CONVERSATION_ID_HEADER: conversation_id,
    }


def _start_memory_run(client, request_id: str, *, headers=None, **fields):
    response = client.post(
        QUERY, headers=headers, json={"request_id": request_id, "message": "귀가 경로 알려줘", **fields},
    )
    assert response.status_code == 202, response.json()
    run = response.json()
    access = {"X-Run-Access-Token": run["run_access_token"]}
    assert client.get(run["status_url"], headers=access).json()["run_status"] == "running"
    return run, access


def test_memory_followup_requires_original_conversation_and_anonymous_session(client, monkeypatch):
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    origin, access = _start_memory_run(client, "memory-origin")
    route = client.post(
        RETURN_ROUTE,
        json={"request_id": "memory-route", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
        headers=_internal_headers(origin["run_id"], origin["conversation_id"]),
    ).json()
    other, other_access = _start_memory_run(client, "memory-other")
    context = {"route_request_id": route["route_request_id"]}
    followup = {
        "request_id": "memory-followup", "message": "아까 경로 알려줘",
        "conversation_id": origin["conversation_id"], "context": context,
    }
    wrong_session = {"Cookie": f"{assistant.ANONYMOUS_COOKIE}={'x' * 43}", **access}
    for body, headers in (
        (followup, {}),
        (followup, wrong_session),
        ({**followup, "conversation_id": other["conversation_id"]}, other_access),
        ({**followup, "conversation_id": None}, access),
        ({**followup, "context": {"route_request_id": "rr_000000"}}, access),
    ):
        rejected = client.post(QUERY, json=body, headers=headers)
        assert rejected.status_code == 403
        assert rejected.json()["error"]["code"] == "FORBIDDEN"

    next_run, _ = _start_memory_run(
        client, "memory-followup", headers=access, conversation_id=origin["conversation_id"], context=context,
    )
    lookup = client.get(route["status_url"], headers=_internal_headers(next_run["run_id"], next_run["conversation_id"]))
    assert lookup.status_code == 200
    assert lookup.json()["route_request_id"] == route["route_request_id"]

    mock_store.route_requests[route["route_request_id"]].submitted_at -= TOKEN_TTL
    assert client.get(route["status_url"], headers=_internal_headers(next_run["run_id"], next_run["conversation_id"])).status_code == 401
    expired = client.post(QUERY, json={**followup, "request_id": "memory-expired"}, headers=access)
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "UNAUTHORIZED"


def test_memory_route_token_compatibility_does_not_grant_conversation_ownership(client):
    route = client.post(
        RETURN_ROUTE,
        json={"request_id": "memory-external", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
    ).json()
    context = {"route_request_id": route["route_request_id"]}
    imported, access = _start_memory_run(
        client, "memory-import", context=context, headers={"X-Route-Access-Token": route["route_access_token"]},
    )
    rejected = client.post(QUERY, json={
        "request_id": "memory-import-next", "message": "아까 경로 알려줘",
        "conversation_id": imported["conversation_id"], "context": context,
    }, headers=access)
    assert rejected.status_code == 403


def test_real_memory_acceptance_replays_after_destination_is_deleted(client, monkeypatch):
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    redis = FakeRedis()
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)
    monkeypatch.setattr("shared.redis.get_redis", lambda: None)
    destination = {"lat": 37.55, "lng": 126.97}
    run, _ = _start_memory_run(client, "real-memory-origin", context={"destination": destination})
    assert destination_key(run["run_id"]) in redis.values
    assert mock_store.assistant_runs[run["run_id"]].request.context.destination is None

    # Stop before any provider call while exercising the real in-memory registry.
    async def fail_route(*_args):
        raise ApiError(400, "ROUTE_INVALID", "모의 경로 실패")

    service = real_routes.RealRouteService()
    monkeypatch.setattr(service, "_resolve_query", fail_route)
    monkeypatch.setattr(real_routes, "get_service", lambda: service)
    headers = _internal_headers(run["run_id"], run["conversation_id"])
    body = {"request_id": "first-worker-key", "festival_id": "fst_000001", "destination": destination}
    first = client.post(RETURN_ROUTE, json=body, headers=headers)
    assert first.status_code == 202
    assert destination_key(run["run_id"]) not in redis.values
    assert client.get(first.json()["status_url"], headers=headers).json()["route_status"] == "unavailable"
    replay = client.post(RETURN_ROUTE, json={**body, "request_id": "new-worker-key"}, headers=headers)
    assert replay.status_code == 202 and replay.json() == first.json()
    assert len(service._records) == 1
    conflict = client.post(RETURN_ROUTE, json={**body, "travel_mode": "walk"}, headers=headers)
    assert conflict.status_code == 409


@pytest.mark.parametrize(("scenario", "final_status", "code"), [
    ("async_ready", "ready", None),
    ("async_unavailable", "failed", "ROUTE_UPSTREAM_ERROR"),
    ("async_timeout", "failed", "ROUTE_TIMEOUT"),
    ("async_no_result", "failed", "ROUTE_NO_RESULT"),
    ("async_secondary_sync_only", "failed", "ROUTE_SECONDARY_SYNC_ONLY"),
])
def test_a06_route_status_follows_a05_without_advancing_mock_processing(
    client, monkeypatch, scenario, final_status, code,
):
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    run, access = _start_memory_run(client, "memory-status")
    internal = _internal_headers(run["run_id"], run["conversation_id"])
    registered = client.post(
        RETURN_ROUTE, headers={**internal, "X-Mock-Scenario": scenario},
        json={"request_id": "memory-status-route", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
    )
    assert registered.status_code == 202
    route_id = registered.json()["route_request_id"]
    pending = client.get(run["status_url"], headers=access).json()
    assert pending["run_status"] == "succeeded"
    assert pending["route"] == {"status": "pending", "code": None, "retry_after_s": 2}
    assert pending["answer"] == assistant.ROUTE_PENDING_ANSWER
    assert pending["route_request_id"] == route_id
    assert pending["route_festival_id"] == "fst_000001"
    assert mock_store.route_requests[route_id].status == "queued"
    assert len(mock_store.route_requests) == 1
    route_token = pending["route_access_token"]
    assert route_token
    assert route_token not in client.get(run["events_url"], headers=access).text
    for _ in range(2):
        assert client.get(registered.json()["status_url"], headers={"X-Route-Access-Token": route_token}).status_code == 200
    completed = client.get(run["status_url"], headers=access).json()
    assert completed["route"] == {"status": final_status, "code": code, "retry_after_s": None}
    assert completed["route_request_id"] == route_id
    assert completed["route_festival_id"] == "fst_000001"
    if code == "ROUTE_SECONDARY_SYNC_ONLY":
        assert "새 귀가 경로" in completed["answer"]
        assert completed["route_access_token"] is None
    else:
        assert completed["answer"] == (assistant.ROUTE_ANSWER if final_status == "ready" else assistant.ROUTE_CHECK_ANSWER)
        assert completed["route_access_token"] == route_token
    mock_store.route_requests[route_id].submitted_at -= TOKEN_TTL
    expired = client.get(run["status_url"], headers=access).json()
    assert expired["route"] == {"status": "failed", "code": "ROUTE_ACCESS_EXPIRED", "retry_after_s": None}
    assert expired["answer"] == assistant.ROUTE_EXPIRED_ANSWER
    assert expired["route_access_token"] is None
    assert expired["route_festival_id"] is None


def test_a06_ready_route_without_displayable_candidates_is_failed(client, monkeypatch):
    from api.services import mock_routes

    run, access = _start_memory_run(client, "memory-empty-candidates")
    monkeypatch.setattr(mock_routes, "_ready_payload", lambda *_: {
        "route_candidates": [{"candidate_id": "c1", "service_running": False}],
        "completed_valid_route": True,
    })
    result = client.get(run["status_url"], headers=access).json()
    assert result["route"] == {"status": "failed", "code": "ROUTE_NO_RESULT", "retry_after_s": None}


def test_a06_route_forbidden_tool_result_is_reflected_in_status(client, monkeypatch):
    from api.services import mock_assistant

    monkeypatch.setenv("ASSISTANT_PROVIDER", "openai")
    monkeypatch.setattr(mock_assistant, "_run_real_assistant", lambda *_: {
        "run_status": "succeeded",
        "answer": "경로 도구 결과",
        "used_tools": [{"tool": "get_route_request_status", "ok": False, "error_code": "FORBIDDEN"}],
        "is_mock": False,
    })
    run, access = _start_memory_run(client, "memory-status-forbidden")
    result = client.get(run["status_url"], headers=access).json()
    assert result["run_status"] == "succeeded"
    assert result["route"] == {"status": "forbidden", "code": "FORBIDDEN", "retry_after_s": None}
    assert result["answer"] == assistant.ROUTE_FORBIDDEN_ANSWER
    assert result["route_access_token"] is None
    assert result["route_festival_id"] is None


@pytest.mark.parametrize("status", ["ready", "clarification_needed"])
def test_a06_route_context_preserves_masked_non_route_answer(client, monkeypatch, status):
    from api.services import mock_assistant

    route = client.post(
        RETURN_ROUTE,
        json={"request_id": "context-only-route", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
    ).json()
    route_id = route["route_request_id"]
    answer = "어느 장소인가요? 연락처는 010-1234-5678"
    monkeypatch.setenv("ASSISTANT_PROVIDER", "openai")
    monkeypatch.setattr(mock_assistant, "_run_real_assistant", lambda *_: {
        "run_status": "succeeded", "answer": answer,
        "route_request_id": route_id if status == "clarification_needed" else None,
    })
    monkeypatch.setattr(assistant_internal, "return_route_status", lambda *_, **__: ({"status": status}, None, None))
    run, access = _start_memory_run(
        client, "context-only-answer", context={"route_request_id": route_id},
        headers={"X-Route-Access-Token": route["route_access_token"]},
    )
    result = client.get(run["status_url"], headers=access).json()
    assert result["route"]["status"] == status
    assert result["answer"] == assistant.mask_private_text(answer)
    assert "010-1234-5678" not in result["answer"]


def test_logged_in_memory_run_internal_auth_expires(client, monkeypatch):
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    owner, _, _ = register_and_login(client, "Deadline")
    response = client.post(QUERY, headers=owner, json={"request_id": "memory-deadline", "message": "귀가 길"})
    assert response.status_code == 202
    run = response.json()
    assert client.get(run["status_url"], headers=owner).json()["run_status"] == "running"
    internal = _internal_headers(run["run_id"], run["conversation_id"])
    body = {"request_id": "memory-deadline-route", "festival_id": "fst_000001", "destination": {"query": "서울역"}}
    registered = client.post(RETURN_ROUTE, headers=internal, json=body)
    assert registered.status_code == 202
    started_at = datetime.fromisoformat(mock_store.assistant_runs[run["run_id"]].started_at)
    monkeypatch.setattr(assistant, "now", lambda: started_at + timedelta(seconds=TOTAL_SECONDS + 1))
    assert client.post(RETURN_ROUTE, headers=internal, json=body).status_code == 403
    assert client.get(registered.json()["status_url"], headers=internal).status_code == 403


def test_memory_run_deletes_destination_when_completion_raises(client, monkeypatch):
    from api.services import mock_assistant

    redis = FakeRedis()
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)

    async def fail_completion(*_args, **_kwargs):
        raise ApiError(503, "AI_AGENT_FAILED", "모의 실행 실패")

    monkeypatch.setattr(mock_assistant, "complete_run", fail_completion)
    run, access = _start_memory_run(client, "memory-exception", context={"destination": {"query": "서울역"}})
    key = destination_key(run["run_id"])
    assert key in redis.values
    assert client.get(run["status_url"], headers=access).status_code == 503
    assert key not in redis.values


def test_a04_normalizes_defaults_only_for_internal_calls(client, monkeypatch):
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    run, _ = _start_memory_run(client, "memory-normalized-body")
    headers = _internal_headers(run["run_id"], run["conversation_id"])
    body = {"request_id": "default-body-route", "festival_id": "fst_000001", "destination": {"query": "서울역"}}
    with_defaults = {
        **body, "travel_mode": "transit", "destination": {"type": "place", "query": "서울역"},
        "origin": {"type": "festival"}, "user_constraints": {"with_child": False},
    }
    first = client.post(RETURN_ROUTE, headers=headers, json=body)
    replay = client.post(RETURN_ROUTE, headers=headers, json=with_defaults)
    assert first.status_code == replay.status_code == 202
    assert first.json() == replay.json()
    assert client.post(RETURN_ROUTE, json=body).status_code == 202
    external_replay = client.post(RETURN_ROUTE, json=with_defaults)
    assert external_replay.status_code == 409
    assert external_replay.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def _active_db_run(
    *,
    run_id: str = "run_01TESTRUN001",
    conversation_id: str = "cv_01TESTCV0001",
    run_kind: str = "chat",
    run_status: str = "running",
    user_id=None,
    user_status: str | None = None,
    run_token_hash: str | None = "token-hash",
    queued_at: datetime | None = None,
    started_at: datetime | None = None,
    purged_at: datetime | None = None,
    execution_context: dict | None = None,
) -> dict[str, object]:
    now = assistant.now()
    return {
        "run_id": run_id,
        "conversation_id": conversation_id,
        "run_kind": run_kind,
        "run_status": run_status,
        "user_id": user_id,
        "user_status": user_status,
        "run_token_hash": run_token_hash,
        "queued_at": queued_at or now,
        "started_at": started_at or now,
        "purged_at": purged_at,
        "execution_context": execution_context or {},
    }


def _patch_internal_db_run(monkeypatch: pytest.MonkeyPatch, row: dict[str, object] | None) -> None:
    class _Db:
        def execute(self, *_args, **_kwargs):
            return _MappingResult(row)

    @contextmanager
    def fake_tx():
        yield _Db()

    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    monkeypatch.setattr(assistant_internal, "transaction", fake_tx)


def test_destination_store_key_format_ttl_validation_and_deletion():
    redis = FakeRedis()
    store = AssistantDestinationStore(redis)
    run_id = "run_01TESTDEST01"

    assert destination_key(run_id) == f"assistant:destination:{run_id}"
    assert DESTINATION_TTL_SECONDS == 600

    store.save(run_id, PlaceEndpoint(query="서울역"))
    key = f"assistant:destination:{run_id}"
    assert redis.ttls[key] == 600
    assert json.loads(redis.values[key]) == {"type": "place", "query": "서울역"}

    loaded = store.load(run_id)
    assert loaded == PlaceEndpoint(query="서울역")

    store.save(run_id, PlaceEndpoint(lat=37.5547, lng=126.9707))
    assert store.load(run_id) == PlaceEndpoint(lat=37.5547, lng=126.9707)

    store.delete(run_id)
    assert store.load(run_id) is None

    with pytest.raises(ValueError):
        destination_key("bad-id")


def test_a06_register_stores_destination_only_in_redis_not_db_and_logs(client, monkeypatch, caplog):
    redis = FakeRedis()
    db_inserts: list[dict[str, object]] = []
    secret_place = "테스트목적지광장 123"

    class _Db:
        def scalar(self, *_args, **_kwargs):
            return "active"

        def execute(self, statement, params=None):
            sql = str(statement)
            if "INSERT INTO public.assistant_runs" in sql:
                db_inserts.append(dict(params or {}))
                return _MappingResult(params["run_id"])
            return _MappingResult(None)

    @contextmanager
    def fake_tx():
        yield _Db()

    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", TEST_ASSISTANT_SECRET)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(assistant_repo, "transaction", fake_tx)
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)

    with caplog.at_level("INFO", logger="uvicorn.error.api_requests"):
        response = client.post(
            QUERY,
            json={
                "request_id": "dest-req-0001",
                "message": "귀가 길 알려줘",
                "context": {
                    "festival_id": "fst_000001",
                    "destination": {"query": secret_place},
                },
            },
        )
    assert response.status_code == 202
    run_id = response.json()["run_id"]
    assert len(db_inserts) == 1
    stored_context = json.loads(str(db_inserts[0]["context"]))
    assert "destination" not in stored_context
    assert secret_place not in str(db_inserts[0])
    assert secret_place not in caplog.text

    key = destination_key(run_id)
    assert key in redis.values
    assert redis.ttls[key] == 600
    assert json.loads(redis.values[key]) == {"type": "place", "query": secret_place}


def test_a06_register_rejects_invalid_destination_and_fails_closed_when_redis_unavailable(client, monkeypatch):
    bad = client.post(
        QUERY,
        json={
            "request_id": "dest-bad-0001",
            "message": "귀가 길 알려줘",
            "context": {"destination": {"query": "서울역", "lat": 37.5, "lng": 126.9}},
        },
    )
    assert bad.status_code == 422
    assert "context.destination" in bad.json()["error"]["message"]

    class _Db:
        def execute(self, statement, params=None):
            if "INSERT INTO public.assistant_runs" in str(statement):
                return _MappingResult(params["run_id"])
            return _MappingResult(None)

    @contextmanager
    def fake_tx():
        yield _Db()

    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", TEST_ASSISTANT_SECRET)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(assistant_repo, "transaction", fake_tx)

    def broken_redis(*_args, **_kwargs):
        raise RedisConnectionError("test unavailable")

    monkeypatch.setattr(Redis, "from_url", broken_redis)
    unavailable = client.post(
        QUERY,
        json={
            "request_id": "dest-redis-down-01",
            "message": "귀가 길 알려줘",
            "context": {"destination": {"query": "서울역"}},
        },
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "AI_AGENT_FAILED"


def test_a06_register_deletes_redis_destination_when_db_commit_fails(client, monkeypatch):
    redis = FakeRedis()

    class _Db:
        def execute(self, statement, params=None):
            if "INSERT INTO public.assistant_runs" in str(statement):
                return _MappingResult(params["run_id"])
            return _MappingResult(None)

    @contextmanager
    def failing_commit_tx():
        yield _Db()
        raise assistant.unavailable()

    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", TEST_ASSISTANT_SECRET)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(assistant_repo, "transaction", failing_commit_tx)
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)

    response = client.post(
        QUERY,
        json={
            "request_id": "dest-commit-fail-01",
            "message": "귀가 길 알려줘",
            "context": {"destination": {"query": "서울역"}},
        },
    )
    assert response.status_code == 503
    assert redis.values == {}
    assert len(redis.deleted) == 1


def test_worker_load_reads_destination_and_finish_keeps_on_retry_then_deletes_on_terminal(monkeypatch):
    redis = FakeRedis()
    run_id = "run_01TESTWORK01"
    AssistantDestinationStore(redis).save(run_id, PlaceEndpoint(query="강남역"))
    now = datetime(2026, 12, 11, 1, 0, tzinfo=timezone.utc)

    row = {
        "request_id": "worker-dest-001",
        "conversation_id": "cv_01TESTWORK01",
        "message": "귀가 길 알려줘",
        "execution_context": {"festival_id": "fst_000001", "reference_date": "2026-12-11"},
        "queued_at": now,
    }
    completed_row = {
        "conversation_id": "cv_01TESTWORK01",
        "execution_context": {"festival_id": "fst_000001"},
        "run_status": "succeeded",
    }

    class _Db:
        def __init__(self, *, retry_rowcount: int = 1) -> None:
            self.retry_rowcount = retry_rowcount

        def scalar(self, *_args, **_kwargs):
            return None

        def execute(self, statement, _params=None):
            sql = str(statement)
            if "FROM public.assistant_runs WHERE" in sql and "run_id <> :run_id" not in sql:
                return _MappingResult(row)
            if "run_id <> :run_id" in sql:
                return _MappingResult(rows=[])
            if "SET run_status = 'retrying'" in sql:
                return SimpleNamespace(rowcount=self.retry_rowcount)
            if "UPDATE public.assistant_runs SET" in sql:
                return _MappingResult(completed_row)
            return _MappingResult(None)

    @contextmanager
    def fake_tx():
        yield _Db()

    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(assistant_queue, "transaction", fake_tx)
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)

    queue = PostgresAssistantQueue()
    claim1 = Claim(run_id, 1, 30.0)
    loaded = queue.load(claim1)
    assert loaded is not None
    assert loaded.query.context.destination == PlaceEndpoint(query="강남역")
    assert destination_key(run_id) in redis.values

    # Transient retry preserves temporary destination for attempt 2.
    queue.finish(claim1, AgentResult(error_code="AI_AGENT_FAILED", retryable=True), retry=True)
    assert destination_key(run_id) in redis.values

    # Terminal completion deletes the temporary destination.
    queue.finish(Claim(run_id, 2, 30.0), AgentResult(answer="귀가 경로 안내"))
    assert destination_key(run_id) not in redis.values


def test_a04_internal_auth_rejects_missing_wrong_or_unconfigured_token(client, monkeypatch):
    _patch_internal_db_run(monkeypatch, _active_db_run())
    body = {"request_id": "internal-a04-01", "festival_id": "fst_000001", "destination": {"query": "서울역"}}

    # Run/conversation headers without internal token -> 403
    no_token = client.post(
        RETURN_ROUTE,
        json=body,
        headers={
            assistant_internal.RUN_ID_HEADER: "run_01TESTRUN001",
            assistant_internal.CONVERSATION_ID_HEADER: "cv_01TESTCV0001",
        },
    )
    assert no_token.status_code == 403

    # Wrong internal token -> 403
    wrong_token = client.post(
        RETURN_ROUTE,
        json=body,
        headers=_internal_headers("run_01TESTRUN001", "cv_01TESTCV0001", token="test-wrong-internal-token"),
    )
    assert wrong_token.status_code == 403

    # Unconfigured env var -> 403 (fail closed)
    monkeypatch.delenv(assistant_internal.INTERNAL_TOKEN_ENV, raising=False)
    unconfigured = client.post(
        RETURN_ROUTE,
        json=body,
        headers=_internal_headers("run_01TESTRUN001", "cv_01TESTCV0001"),
    )
    assert unconfigured.status_code == 403

    # Missing conversation header -> 403
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    missing_cv = client.post(
        RETURN_ROUTE,
        json=body,
        headers={
            assistant_internal.INTERNAL_TOKEN_HEADER: TEST_INTERNAL_TOKEN,
            assistant_internal.RUN_ID_HEADER: "run_01TESTRUN001",
        },
    )
    assert missing_cv.status_code == 403


@pytest.mark.parametrize(
    "bad_run",
    [
        None,
        _active_db_run(run_status="queued"),
        _active_db_run(run_status="succeeded"),
        _active_db_run(run_status="failed"),
        _active_db_run(run_kind="visit_course"),
        _active_db_run(conversation_id="cv_01OTHERCV001"),
        _active_db_run(purged_at=datetime.now(timezone.utc)),
        _active_db_run(user_id=uuid4(), user_status="withdrawn"),
        _active_db_run(run_token_hash=None),
        _active_db_run(queued_at=datetime.now(timezone.utc) - timedelta(minutes=11)),
        _active_db_run(started_at=datetime.now(timezone.utc) - timedelta(seconds=TOTAL_SECONDS + 5)),
    ],
)
def test_a04_internal_auth_enforces_active_run_and_owner_checks(client, monkeypatch, bad_run):
    _patch_internal_db_run(monkeypatch, bad_run)
    response = client.post(
        RETURN_ROUTE,
        json={"request_id": f"owner-check-{uuid4().hex[:8]}", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
        headers=_internal_headers("run_01TESTRUN001", "cv_01TESTCV0001"),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_a04_internal_links_run_id_and_deletes_redis_destination_after_acceptance(client, monkeypatch, caplog):
    redis = FakeRedis()
    run_id = "run_01TESTRUN001"
    cv_id = "cv_01TESTCV0001"
    AssistantDestinationStore(redis).save(run_id, PlaceEndpoint(query="서울역"))
    _patch_internal_db_run(monkeypatch, _active_db_run(run_id=run_id, conversation_id=cv_id, user_id=uuid4(), user_status="active"))
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)

    # Failed A04 (400 invalid destination) must NOT delete temporary destination prematurely.
    invalid = client.post(
        RETURN_ROUTE,
        json={"request_id": "internal-fail-01", "festival_id": "fst_000001", "destination": {"query": "없는곳"}},
        headers=_internal_headers(run_id, cv_id),
    )
    assert invalid.status_code == 400
    assert destination_key(run_id) in redis.values

    # Accepted A04 links route_request.run_id and deletes assistant:destination:{run_id}.
    with caplog.at_level("INFO", logger="uvicorn.error.api_requests"):
        accepted = client.post(
            RETURN_ROUTE,
            json={"request_id": "internal-ok-0001", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
            headers=_internal_headers(run_id, cv_id),
        )
    assert accepted.status_code == 202
    route_id = accepted.json()["route_request_id"]
    assert "route_access_token" not in accepted.json()
    assert "X-Route-Access-Token" not in accepted.headers
    assert mock_store.route_requests[route_id].run_id == run_id
    assert destination_key(run_id) not in redis.values
    assert TEST_INTERNAL_TOKEN not in caplog.text
    assert assistant_internal.return_request_key(run_id) not in caplog.text + accepted.text
    assert "서울역" not in caplog.text

    replay_body = {"request_id": "new-worker-key", "festival_id": "fst_000001", "destination": {"query": "서울역"}}
    replay = client.post(RETURN_ROUTE, json=replay_body, headers=_internal_headers(run_id, cv_id))
    assert replay.status_code == 202
    assert replay.json() == accepted.json()
    for changed in (
        {"destination": {"query": "시청역"}},
        {"festival_id": "fst_zzzzzz"},
        {"travel_mode": "walk"},
    ):
        conflict = client.post(
            RETURN_ROUTE, json={**replay_body, **changed}, headers=_internal_headers(run_id, cv_id),
        )
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(mock_store.route_requests) == 1

    external_hijack = client.post(
        RETURN_ROUTE,
        json={**replay_body, "request_id": assistant_internal.return_request_key(run_id)},
    )
    assert external_hijack.status_code == 403

    _patch_internal_db_run(monkeypatch, _active_db_run(run_id="run_01OTHERRUN02", conversation_id=cv_id))
    other_run = client.post(
        RETURN_ROUTE,
        json={"request_id": "internal-ok-0001", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
        headers=_internal_headers("run_01OTHERRUN02", cv_id),
    )
    assert other_run.status_code == 202
    assert other_run.json()["route_request_id"] != route_id


def test_a05_preserves_external_auth_and_enforces_internal_route_binding(client, monkeypatch):
    run_id = "run_01TESTRUN001"
    cv_id = "cv_01TESTCV0001"
    _patch_internal_db_run(monkeypatch, _active_db_run(run_id=run_id, conversation_id=cv_id))

    # External route (not linked to run_id)
    ext = client.post(
        RETURN_ROUTE,
        json={"request_id": "ext-route-0001", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
    ).json()
    # Internal route (linked to run_id)
    linked = client.post(
        RETURN_ROUTE,
        json={"request_id": "int-route-0001", "festival_id": "fst_000001", "destination": {"query": "서울역"}},
        headers=_internal_headers(run_id, cv_id),
    ).json()

    # External A05 still requires X-Route-Access-Token.
    assert client.get(linked["status_url"]).status_code == 401
    assert client.get(linked["status_url"], headers={"X-Route-Access-Token": "wrong"}).status_code == 403
    token = mock_store.route_requests[linked["route_request_id"]].access_token
    assert client.get(linked["status_url"], headers={"X-Route-Access-Token": token}).status_code == 200

    # Internal A05 succeeds for the route linked to this active run without X-Route-Access-Token.
    internal_ok = client.get(linked["status_url"], headers=_internal_headers(run_id, cv_id))
    assert internal_ok.status_code == 200
    assert internal_ok.json()["route_status"] == "ready"

    # Internal A05 with an explicit WRONG X-Route-Access-Token must NOT bypass token check.
    wrong_explicit = client.get(
        linked["status_url"],
        headers={**_internal_headers(run_id, cv_id), "X-Route-Access-Token": "rrt_wrong_token"},
    )
    assert wrong_explicit.status_code == 403

    # Internal A05 cannot read an unrelated external route.
    unrelated = client.get(ext["status_url"], headers=_internal_headers(run_id, cv_id))
    assert unrelated.status_code == 403

    # Follow-up run with pre-authorized execution_context.route_request_id can read via internal A05.
    followup_id = "run_01FOLLOWUP02"
    _patch_internal_db_run(
        monkeypatch,
        _active_db_run(
            run_id=followup_id,
            conversation_id=cv_id,
            execution_context={"route_request_id": ext["route_request_id"]},
        ),
    )
    preauth_ok = client.get(ext["status_url"], headers=_internal_headers(followup_id, cv_id))
    assert preauth_ok.status_code == 200
    assert preauth_ok.json()["route_request_id"] == ext["route_request_id"]

    # Follow-up run still cannot read another route not bound to it.
    assert client.get(linked["status_url"], headers=_internal_headers(followup_id, cv_id)).status_code == 403


def test_db_route_store_records_run_id_and_enforces_ttl_on_internal_a05(client, monkeypatch):
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_STORE", "db")
    monkeypatch.setenv("ROUTE_KEY_SECRET", TEST_ROUTE_SECRET)
    run_id = "run_01DBROUTE001"
    cv_id = "cv_01DBROUTE01"
    _patch_internal_db_run(monkeypatch, _active_db_run(run_id=run_id, conversation_id=cv_id))

    now = [datetime(2026, 12, 11, 10, 0, tzinfo=timezone(timedelta(hours=9)))]
    stored_rows: dict[str, dict[str, object]] = {}
    by_request_id: dict[str, dict[str, object]] = {}

    class FakeDbRouteStore(RouteStore):
        def __init__(self) -> None:
            pass

        def register(self, values):
            row = {
                "route_request_id": values["route_id"],
                "request_id": values["request_id"],
                "run_id": values.get("run_id"),
                "request_body_hash": values["body_hash"],
                "access_token_hash": values["token_hash"],
                "direction": values["direction"],
                "festival_id": values["festival_id"],
                "region_code": "SEOUL",
                "festival_lat": values["festival_lat"],
                "festival_lng": values["festival_lng"],
                "origin_type": values["origin_type"],
                "destination_type": values["destination_type"],
                "travel_mode": values["travel_mode"],
                "route_preference": values["route_preference"],
                "constraints": json.loads(values["constraints"]),
                "status": "queued",
                "error_code": None,
                "error_detail": None,
                "submitted_at": values["now"],
                "started_at": None,
                "completed_at": None,
            }
            stored_rows[values["route_id"]] = row
            by_request_id[values["request_id"]] = row
            return True

        def request_for_retry(self, request_id, body_hash, *, run_id=None):
            row = by_request_id.get(request_id)
            if row is None:
                return None
            if row["request_body_hash"] != body_hash:
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", "이미 다른 본문에 사용한 요청 ID입니다.")
            if row["run_id"] != run_id:
                raise ApiError(403, "FORBIDDEN", "이 경로 요청에 접근할 수 없어요.")
            return str(row["route_request_id"])

        def start(self, route_id, started_at):
            stored_rows[route_id]["status"] = "processing"
            stored_rows[route_id]["started_at"] = started_at

        def finish(self, route_id, completed_at, route_key, *, status, error_code, error_detail, result):
            row = stored_rows[route_id]
            row["status"] = status
            row["completed_at"] = completed_at
            row["error_code"] = error_code
            row["error_detail"] = error_detail
            if result is not None:
                row["result"] = {
                    "queried_at": result["queried_at"],
                    "candidates": json.loads(result["candidates"]),
                    "evidence": json.loads(result["evidence"]),
                    "purged_at": None,
                }

        def assistant_route_binding(self, route_id):
            row = stored_rows.get(route_id)
            if row is None or row["direction"] != "return":
                return None
            return {
                "route_request_id": row["route_request_id"],
                "run_id": row["run_id"],
                "access_token_hash": row["access_token_hash"],
                "submitted_at": row["submitted_at"],
            }

        def lookup(self, direction, route_id, token, current_time):
            row = stored_rows.get(route_id)
            if row is None or row["direction"] != direction:
                raise ApiError(404, "ROUTE_REQUEST_NOT_FOUND", "경로 요청을 찾을 수 없어요.")
            if row["access_token_hash"] != token_hash(token):
                raise ApiError(403, "FORBIDDEN", "이 경로를 조회할 수 없는 토큰입니다.")
            if current_time >= row["submitted_at"] + TOKEN_TTL:
                raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰이 만료됐어요. 새로 요청해 주세요.")
            return row, row.get("result")

    class FakeTmap:
        def query(self, query):
            return ProviderResult(
                "tmap",
                "primary",
                now[0].isoformat(),
                [{
                    "candidate_id": "c1",
                    "summary": "지하철 1회",
                    "duration_min": 25,
                    "distance_m": 6000,
                    "walk_m": 400,
                    "transfers": 0,
                    "fare_krw": 1550,
                    "service_running": True,
                    "score": None,
                    "legs": [{"mode": "walk", "duration_min": 5, "distance_m": 400}],
                }],
                [],
            )

    service = real_routes.RealRouteService(
        tmap=FakeTmap,
        quota=SimpleNamespace(try_acquire=lambda _provider: True),
        now=lambda: now[0],
        store=FakeDbRouteStore(),
    )
    monkeypatch.setattr(real_routes, "get_service", lambda: service)

    created = client.post(
        RETURN_ROUTE,
        json={
            "request_id": "db-internal-a04-01",
            "festival_id": "fst_000001",
            "destination": {"lat": 37.55, "lng": 126.97},
        },
        headers=_internal_headers(run_id, cv_id),
    )
    assert created.status_code == 202
    route_id = created.json()["route_request_id"]
    assert stored_rows[route_id]["run_id"] == run_id

    # Internal A05 succeeds within 10-minute TTL.
    deadline = time.monotonic() + 3
    while True:
        ok = client.get(f"{RETURN_ROUTE}/{route_id}", headers=_internal_headers(run_id, cv_id))
        assert ok.status_code == 200
        if ok.json()["route_status"] == "ready" or time.monotonic() >= deadline:
            break
        time.sleep(0.01)
    assert ok.json()["route_status"] == "ready"

    # After 10-minute TTL expires, internal A05 still enforces 401 expiry (existing A05 contract).
    now[0] = now[0] + TOKEN_TTL
    expired = client.get(f"{RETURN_ROUTE}/{route_id}", headers=_internal_headers(run_id, cv_id))
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "UNAUTHORIZED"



def test_scoped_supervisor_and_final_a06_preserve_verified_historical_scope(client, monkeypatch):
    from api.jobs.assistant_runner import _route_metadata
    from agents.roles.route import RouteAgent
    from agents.roles.supervisor import SupervisorAgent, SupervisorRequest
    from agents.conversation_memory import ConversationMemory

    body = {
        "route_request_id": "rr_01M835BMB1QD1DFYQEN3GR8FVK",
        "route_status": "ready", "completed_valid_route": True, "is_mock": False,
        "route_candidates": [{"candidate_id": "c1"}, {"candidate_id": "c2", "path": "private-geometry"}],
        "crowd_decision": {
            "schema_version": "crowd-d-v1", "crowd_recommendation_mode": "historical_subway_conditional",
            "selection_status": "selected", "selected_candidate_id": "c2",
            "uncompared_eligible_ids": ["c3"],
        },
    }
    scoped = _route_metadata(200, body)
    assert "route_candidates" not in scoped
    assert "private-geometry" not in repr(scoped)
    agent = RouteAgent(lambda *_: {"ok": True, "data": scoped})
    result = SupervisorAgent(None, agent).run(
        SupervisorRequest("route_status", route_request_id=body["route_request_id"]), ConversationMemory(),
    )
    assert "과거 지하철 통계 기준 2번 경로" in result.answer

    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    run, access = _start_memory_run(client, "crowd-d-final")
    response = client.post(RETURN_ROUTE, headers=_internal_headers(run["run_id"], run["conversation_id"]),
                           json={"request_id": "crowd-d-route", "festival_id": "fst_000001",
                                 "destination": {"query": "서울역"}})
    assert response.status_code == 202
    registered_id = response.json()["route_request_id"]
    body["route_request_id"] = registered_id
    monkeypatch.setattr(assistant_internal, "_read_return_route", lambda _: (body, "test-token", None))
    ready = client.get(run["status_url"], headers=access).json()
    assert ready["run_status"] == "succeeded"
    assert "과거 지하철 통계 기준 2번 경로" in ready["answer"]
    assert "현재 열차나 전체 경로 혼잡 추천은 아닙니다" in ready["answer"]
    assert "적격 후보 1개는 비교하지 못했습니다" in ready["answer"]
    assert "private-geometry" not in repr(ready)
