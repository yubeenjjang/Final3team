"""Offline A06 -> worker -> Supervisor -> A04 HTTP acceptance path."""

import json
import multiprocessing
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.request import Request

from redis import Redis

from api.jobs import assistant_worker
from api.jobs.assistant_runner import RunInput, ScopedSupervisorRunner
from api.mocks import store as mock_store
from api.providers.route_base import ProviderError, ProviderResult, make_candidate
from api.services import assistant, assistant_internal, real_routes
from .test_assistant_internal_route import FakeRedis


def test_mock_a06_worker_supervisor_a04_completed_http(client, monkeypatch):
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, "test-step59-worker-token")
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_BASE", "http://testserver/api/v1")
    monkeypatch.setenv("ASSISTANT_SUPERVISOR_ENABLED", "true")
    monkeypatch.setenv("ROUTE_KEY_SECRET", "step59-worker-local-only")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    fake_redis = FakeRedis()
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: fake_redis)
    from shared import redis as shared_redis
    monkeypatch.setattr(shared_redis, "get_redis", lambda: None)

    class Tmap:
        def query(self, _query):
            raise ProviderError("temporary", "tmap")

    class Kakao:
        calls = 0

        def query(self, query):
            self.calls += 1
            candidate = make_candidate(
                1, duration_min=30, distance_m=12000, walk_m=600, transfers=0,
                fare_krw=1500,
                legs=[{"mode": "subway", "line": "3호선", "duration_min": 25,
                       "stops": [{"name": "경복궁"}, {"name": "고속터미널"}]},
                      {"mode": "walk", "duration_min": 5,
                       "path": [query.origin, query.destination]}],
                service_running=True,
                bus_crowding={"status": "unsupported", "reason": "unobserved"},
            )
            return ProviderResult("kakao", "secondary", datetime.now(timezone.utc).isoformat(),
                                  [candidate], [])

    kakao = Kakao()
    service = real_routes.RealRouteService(
        tmap=Tmap, kakao=lambda: kakao,
        quota=SimpleNamespace(try_acquire=lambda _name: True),
    )
    monkeypatch.setattr(real_routes, "get_service", lambda: service)
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)

    submitted = client.post("/api/v1/assistant/query", json={
        "request_id": "step59-worker-a06", "message": "축제에서 귀가 경로 알려줘",
        "context": {"festival_id": "fst_000001",
                    "destination": {"lat": 37.5, "lng": 126.9}},
    })
    assert submitted.status_code == 202
    run = submitted.json()
    access = {"X-Run-Access-Token": run["run_access_token"]}
    assert client.get(run["status_url"], headers=access).json()["run_status"] == "running"
    record = mock_store.assistant_runs[run["run_id"]]
    query = record.request.model_copy(update={
        "context": record.request.context.model_copy(update={
            "destination": {"lat": 37.5, "lng": 126.9},
        }),
    })
    # The worker receives an authorized, server-owned destination. All tool
    # traffic uses TestClient HTTP, never urllib's external transport.
    job = RunInput(run["run_id"], query)
    steps = []
    queue = SimpleNamespace(load=lambda _claim: job,
                            step=lambda _claim, node: steps.append(node))
    route_responses = []
    route_timeouts = []

    def transport(request: Request, timeout: float):
        response = client.request(request.get_method(), request.full_url,
                                  content=request.data, headers=dict(request.header_items()))
        if request.full_url.endswith("/routes/return"):
            route_timeouts.append(timeout)
            payload = response.json()
            route_responses.append((response.status_code, payload.get("route_status"),
                                    (payload.get("error") or {}).get("code")))
        return response.status_code, dict(response.headers), response.json()

    monkeypatch.setattr(assistant_worker, "PostgresAssistantQueue", lambda: queue)
    monkeypatch.setattr(assistant_worker, "get_supervisor_runner",
                        lambda: ScopedSupervisorRunner(assistant_worker.get_runner(),
                                                       transport=transport))
    monkeypatch.setattr(assistant_worker.signal, "alarm", lambda _: None, raising=False)
    monkeypatch.setattr(assistant_worker.logging, "disable", lambda _: None)
    receiver, sender = multiprocessing.Pipe(duplex=False)
    with receiver, sender:
        assistant_worker._child(sender, SimpleNamespace(seconds_left=10))
        result, retry = receiver.recv()

    assert retry is False
    assert result.error_code is None
    assert result.route_request_id is not None
    assert kakao.calls == 1
    assert "supervisor" in steps
    assert route_responses == [(200, "ready", None)], route_responses
    assert route_timeouts == [10.0]
    completed_tool = [tool for tool in result.used_tools if tool.tool == "request_return_route"]
    assert len(completed_tool) == 1
    assert completed_tool[0].completion_kind == "kakao_sync_valid"
    assert completed_tool[0].route_request_id == result.route_request_id
    # Mirror assistant_queue.finish: persist only a generic route answer, never
    # the worker's candidate/observation-derived natural-language response.
    record.outcome = {
        "run_status": "succeeded", "answer": assistant.ROUTE_CHECK_ANSWER,
        "used_tools": [tool.model_dump() for tool in result.used_tools],
        "route_request_id": result.route_request_id, "is_mock": result.is_mock,
    }
    assert result.answer not in json.dumps(record.outcome, ensure_ascii=False)
    record.ended_at = assistant.now().isoformat()
    completed = client.get(run["status_url"], headers=access)
    assert completed.status_code == 200
    body = completed.json()
    assert body["run_status"] == "succeeded"
    assert body["route"]["status"] == "ready", body["route"]
    assert body["route"]["requery_available"] is False
    assert body["route_access_token"] is None
    assert body["route_festival_id"] == "fst_000001"
    assert body["answer"] == assistant.ROUTE_ANSWER
    assert body["route_request_id"] == result.route_request_id
    assert kakao.calls == 1
    assert "route_access_token" not in json.dumps(result.model_dump())

    followup = client.post("/api/v1/assistant/query", headers=access, json={
        "request_id": "step59-worker-followup", "message": "귀가 경로 다시 알려줘",
        "conversation_id": run["conversation_id"],
        "context": {"route_request_id": result.route_request_id},
    })
    assert followup.status_code == 202
    followup_run = followup.json()
    followup_access = {"X-Run-Access-Token": followup_run["run_access_token"]}
    assert client.get(followup_run["status_url"], headers=followup_access).json()["run_status"] == "running"
    later = client.get(followup_run["status_url"], headers=followup_access).json()
    assert later["route"]["status"] == "failed"
    assert later["route"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert "새 귀가 경로" in later["answer"]
    assert later["route_request_id"] == result.route_request_id
    assert later["route_festival_id"] == "fst_000001"
    assert later["route_access_token"] is None
    assert kakao.calls == 1
