"""Exercise the A06 worker's internal transport without a model or external provider."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from urllib.parse import urlsplit

import pytest
from redis import Redis

from agents import tools
from api.jobs import assistant_runner, assistant_worker
from api.jobs.assistant_runner import AgentResult, RunInput, ScopedSupervisorRunner, UsedTool
from api.mocks.store import assistant_runs, route_requests
from api.repositories.route_store import TOKEN_TTL
from api.schemas.assistant import AssistantRequest
from api.services import assistant, assistant_destination

from .test_assistant_internal_route import FakeRedis, _start_memory_run


TEST_TOKEN = "test-worker-internal-credential"
DESTINATION = {"query": "시험용 목적지 원문"}
ROUTE_ID = "rr_123456"
RETURN_PATH = "/api/v1/routes/return"


@pytest.fixture(autouse=True)
def configured_worker(monkeypatch):
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_BASE", "http://testserver/api/v1/")
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")


def _job(run_id="run_123456", conversation_id="cv_123456", *, route_id=None, message="귀가 길 알려줘"):
    context = {"festival_id": "fst_000001", "route_request_id": route_id}
    if route_id is None:
        context["destination"] = DESTINATION
    return RunInput(run_id, AssistantRequest(request_id="test-scoped-run", conversation_id=conversation_id,
                                             message=message, context=context))


def _unused_festival():
    festival = Mock()
    festival.run.side_effect = AssertionError("이 귀가 요청은 기존 Festival 실행기를 호출하지 않습니다")
    return festival


def test_default_runner_and_explicit_supervisor_factory(monkeypatch):
    festival = _unused_festival()
    monkeypatch.setattr(assistant_runner, "_festival_runner", lambda: festival)
    assert isinstance(assistant_runner.get_runner(), assistant_runner.AssistantRunner)
    assert isinstance(assistant_runner.get_supervisor_runner(), ScopedSupervisorRunner)


@pytest.mark.parametrize('rag_enabled', ['true', 'false'])
@pytest.mark.parametrize('supervisor_enabled', ['true', 'false'])
@pytest.mark.parametrize('message', ['귀가 경로 알려줘', '우리 집까지 어떻게 가?', '집으로 어떻게 가?', '서울로 가는 길'])
def test_worker_missing_destination_guidance(monkeypatch, rag_enabled, supervisor_enabled, message):
    monkeypatch.setenv('ASSISTANT_RAG_ENABLED', rag_enabled)
    monkeypatch.setenv('ASSISTANT_SUPERVISOR_ENABLED', supervisor_enabled)
    job = RunInput('run_123456', AssistantRequest(
        request_id='missing-destination', conversation_id='cv_123456', message=message,
        context={'festival_id': 'fst_000001'},
    ))
    queue = SimpleNamespace(load=lambda _claim: job, step=Mock())
    festival = Mock()
    festival.run.return_value = AgentResult(answer='기존 Festival 실행기 응답')
    monkeypatch.setattr(assistant_runner, '_festival_runner', lambda: festival)
    monkeypatch.setattr(assistant_worker, 'PostgresAssistantQueue', lambda: queue)
    monkeypatch.setattr(assistant_worker.signal, 'alarm', Mock())
    monkeypatch.setattr(assistant_worker.logging, 'disable', Mock())
    monkeypatch.setattr(tools, '_http_transport', lambda *_: pytest.fail('목적지 없이 경로 호출'))

    sender = MagicMock()
    assistant_worker._child(sender, SimpleNamespace(seconds_left=10))
    result, retry = sender.send.call_args.args[0]
    assert retry is False
    if supervisor_enabled == 'true':
        assert result.answer == "돌아갈 목적지를 알려주세요. 아래 '귀가 목적지' 칸에 역이나 장소 이름을 입력해도 돼요."
        festival.run.assert_not_called()
    else:
        assert result == festival.run.return_value
        festival.run.assert_called_once()


def test_route_calls_use_exact_headers_for_each_execution(monkeypatch):
    calls = []

    def fake_http(request, timeout):
        headers = {name.lower(): value for name, value in request.header_items()}
        scoped = {name: value for name, value in headers.items() if name.startswith("x-assistant-")}
        calls.append((request.get_method(), urlsplit(request.full_url).path, scoped))
        assert "x-route-access-token" not in headers
        assert not any(name.lower().startswith("x-assistant-") for name in request.headers)
        if request.get_method() == "POST":
            assert json.loads(request.data)["destination"]["query"] == DESTINATION["query"]
            return 202, {}, {"route_request_id": ROUTE_ID, "route_status": "queued"}
        return 200, {}, {"route_request_id": ROUTE_ID, "route_status": "processing"}

    monkeypatch.setattr(tools, "_http_transport", fake_http)
    runner = ScopedSupervisorRunner(_unused_festival())
    origin = runner.run(_job(), Mock())
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_TOKEN", "test-rotated-credential")
    followup = runner.run(_job("run_abcdef", "cv_abcdef", route_id=ROUTE_ID), Mock())
    assert calls == [
        ("POST", RETURN_PATH, {
            "x-assistant-internal-token": TEST_TOKEN,
            "x-assistant-run-id": "run_123456",
            "x-assistant-conversation-id": "cv_123456",
        }),
        ("GET", f"{RETURN_PATH}/{ROUTE_ID}", {
            "x-assistant-internal-token": "test-rotated-credential",
            "x-assistant-run-id": "run_abcdef",
            "x-assistant-conversation-id": "cv_abcdef",
        }),
    ]
    assert origin.route_request_id == followup.route_request_id == ROUTE_ID
    assert origin.used_tools == [UsedTool(tool="request_return_route", ok=True)]
    assert followup.used_tools == [UsedTool(tool="get_route_request_status", ok=True)]


@pytest.mark.parametrize(("token", "conversation_id"), [(None, "cv_123456"), ("  ", "cv_123456"), (TEST_TOKEN, None)])
def test_missing_scope_uses_legacy_lane_without_constructing_tools(monkeypatch, token, conversation_id):
    if token is None:
        monkeypatch.delenv("ASSISTANT_INTERNAL_API_TOKEN")
    else:
        monkeypatch.setenv("ASSISTANT_INTERNAL_API_TOKEN", token)
    create_tools = Mock(side_effect=AssertionError("도구를 만들 수 없는 실행"))
    monkeypatch.setattr(tools, "ToolExecutor", create_tools)
    festival = Mock()
    festival.run.return_value = AgentResult(answer="기존 축제 날씨 안내")
    runner = ScopedSupervisorRunner(festival)

    ordinary = _job(conversation_id=conversation_id, message="날씨 알려줘")
    step = Mock()
    assert runner.run(ordinary, step) == festival.run.return_value
    festival.run.assert_called_once_with(ordinary, step)
    festival.run.side_effect = RuntimeError(f"원문 오류 {TEST_TOKEN}")
    route = runner.run(_job(conversation_id=conversation_id), step)
    assert route.answer == assistant.ROUTE_CHECK_ANSWER
    assert not route.used_tools and route.route_request_id is None
    assert TEST_TOKEN not in route.model_dump_json()
    festival.run.assert_called_once()
    create_tools.assert_not_called()


@pytest.mark.parametrize("status", [202, 403, None])
def test_transport_keeps_private_values_out_of_outputs_and_logs(caplog, status):
    private_text = f"{TEST_TOKEN} {DESTINATION['query']}"
    path_token = "test-public-route-credential"

    def fake_http(_request, _timeout):
        if status is None:
            raise OSError(private_text)
        return status, {"X-Request-ID": private_text, "X-Route-Access-Token": path_token}, {
            "route_request_id": ROUTE_ID, "route_status": "queued",
            "error": {"code": "FORBIDDEN", "message": private_text}, "destination": DESTINATION,
            "route_access_token": path_token, "route_candidates": [{"summary": private_text}],
        }

    runner = ScopedSupervisorRunner(_unused_festival(), transport=fake_http)
    job = _job()
    with caplog.at_level(logging.INFO):
        result = runner.run(job, Mock())
    assert result.used_tools == [UsedTool(tool="request_return_route", ok=status == 202,
                                          error_code={403: "FORBIDDEN", None: "TOOL_TIMEOUT"}.get(status))]
    output = " ".join([repr(runner), repr(job), repr(job.query), repr(result),
                       result.model_dump_json(), result.answer, caplog.text])
    for private_value in (TEST_TOKEN, DESTINATION["query"], path_token):
        assert private_value not in output


def test_process_local_api_accepts_replay_and_checks_conversation(client, monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://fake-redis")
    redis = FakeRedis()
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)
    seen = []

    def in_process(request, _timeout):
        path = urlsplit(request.full_url).path
        headers = dict(request.header_items())
        assert not any(key.lower() == "x-route-access-token" for key in headers)
        response = client.request(request.get_method(), path, headers=headers, content=request.data)
        body = response.json()
        if request.get_method() == "POST":
            assert "route_access_token" not in body
            assert "X-Route-Access-Token" not in response.headers
        seen.append((response.status_code, body.get("route_request_id")))
        return response.status_code, response.headers, body

    runner = ScopedSupervisorRunner(_unused_festival(), transport=in_process)
    origin, access = _start_memory_run(client, "scoped-origin", context={"festival_id": "fst_000001",
                                                                         "destination": DESTINATION})
    stored = assistant_runs[origin["run_id"]].request
    assert stored.context.destination is None
    destination = assistant_destination.load_destination(origin["run_id"])
    assert destination.query == DESTINATION["query"]
    query = stored.model_copy(update={"conversation_id": origin["conversation_id"],
                                     "context": stored.context.model_copy(update={"destination": destination})})
    initial_job = RunInput(origin["run_id"], query)
    first = runner.run(initial_job, Mock())
    route_id = first.route_request_id
    assert route_id and first.is_mock
    assert assistant_destination.load_destination(origin["run_id"]) is None
    assert runner.run(initial_job, Mock()).route_request_id == route_id
    assert list(route_requests) == [route_id]
    retry = _job(origin["run_id"], origin["conversation_id"], route_id=route_id)
    assert runner.run(retry, Mock()).route_request_id == route_id

    next_run, _ = _start_memory_run(client, "scoped-followup", headers=access,
                                    conversation_id=origin["conversation_id"], context={"route_request_id": route_id})
    followup = _job(next_run["run_id"], next_run["conversation_id"], route_id=route_id)
    assert runner.run(followup, Mock()).route_request_id == route_id

    other, other_access = _start_memory_run(client, "scoped-other")
    assert client.post("/api/v1/assistant/query", headers=other_access, json={
        "request_id": "scoped-forbidden", "message": "귀가 상태 알려줘",
        "conversation_id": other["conversation_id"], "context": {"route_request_id": route_id},
    }).status_code == 403
    forbidden = runner.run(_job(other["run_id"], other["conversation_id"], route_id=route_id), Mock())
    assert forbidden.route_request_id is None
    assert forbidden.used_tools == [UsedTool(tool="get_route_request_status", ok=False, error_code="FORBIDDEN")]

    route_requests[route_id].submitted_at -= TOKEN_TTL
    expired = runner.run(followup, Mock())
    assert expired.route_request_id is None
    assert expired.used_tools == [UsedTool(tool="get_route_request_status", ok=False,
                                           error_code="ROUTE_ACCESS_EXPIRED")]
    assert seen == [(202, route_id), (202, route_id), (200, route_id), (200, route_id), (403, None), (401, None)]


def test_sentence_destination_routes_from_verified_named_festival(monkeypatch):
    from urllib.parse import parse_qs

    from agents.rag import assistant_chat

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat, "occurrence_answer", lambda **_: pytest.fail("route used RAG"))
    query = AssistantRequest(request_id="test-painters-return", conversation_id="cv_123456",
                             message="페인터즈 축제가 끝나고 집에 가는 방법 알려줘. 축제주소에서 강남역으로 갈거야")
    query = assistant_destination.with_inferred_destination(query)
    assert query.context.destination.query == "강남역"
    assert "강남역" not in query.message

    def fake_http(request, _timeout):
        url = urlsplit(request.full_url)
        details = {"festival_id": "fst_000001", "name": "페인터즈", "source": "tourapi",
                   "last_synced_at": "2026-12-17T12:00:00+09:00", "venue_name": "공연장",
                   "lat": 37.56, "lng": 126.97}
        if url.path.endswith("/festivals"):
            assert parse_qs(url.query)["q"] == ["페인터즈"]
            return 200, {}, {"items": [details]}
        if url.path.endswith("/festivals/fst_000001"):
            return 200, {}, details
        assert url.path == RETURN_PATH
        body = json.loads(request.data)
        assert body["festival_id"] == "fst_000001"
        assert body["destination"]["query"] == "강남역"
        return 202, {}, {"route_request_id": ROUTE_ID, "route_status": "queued"}

    monkeypatch.setattr(tools, "_http_transport", fake_http)
    monkeypatch.setattr(assistant_runner, "_festival_runner", _unused_festival)
    result = assistant_runner.get_runner().run(RunInput("run_123456", query), Mock())
    assert result.route_request_id == ROUTE_ID
    assert result.selected_festival_id == "fst_000001"
    assert [tool.tool for tool in result.used_tools] == ["search_festivals", "request_return_route"]
