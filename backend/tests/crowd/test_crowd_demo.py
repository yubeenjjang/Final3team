"""Local, single-request crowd demo through the real Assistant runner and API."""

import json
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from agents import festival_agent
from agents.tools import FESTIVAL_TOOLS, ToolExecutor
from api.jobs.assistant_runner import RunInput, get_runner
from api.main import app
from api.schemas.assistant import AssistantContext, AssistantRequest

FESTIVAL = "fst_000001"
REQUEST_ID = "crowd-demo-test-001"
TOKEN = "test-only-crowd-demo-token"


@pytest.fixture
def configured(monkeypatch):
    for key, value in {
        "APP_ENV": "local", "CROWD_PROVIDER": "mock", "FESTIVAL_DATA": "mock",
        "ASSISTANT_PROVIDER": "openai", "OPENAI_API_KEY": "test-only",
        "ASSISTANT_INTERNAL_API_BASE": "http://127.0.0.1:8001/api/v1",
        "ASSISTANT_CROWD_DEMO_ENABLED": "true",
        "ASSISTANT_CROWD_DEMO_REQUEST_ID": REQUEST_ID,
        "ASSISTANT_CROWD_DEMO_FESTIVAL_ID": FESTIVAL,
        "CROWD_RECHECK_TOKEN": TOKEN,
        "ASSISTANT_ALLOW_MOCK_DATA": "0", "CROWD_SEOUL_DAILY_LIMIT": "0",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("ASSISTANT_FESTIVAL_RUNNER", raising=False)


def _headers(scenario):
    return {"X-Mock-Scenario": scenario, "X-Crowd-Demo-Request-ID": REQUEST_ID,
            "X-Crowd-Recheck-Token": TOKEN}


def test_demo_api_requires_local_mock_and_internal_identity(configured, monkeypatch):
    with TestClient(app) as client:
        monkeypatch.setenv("ASSISTANT_CROWD_DEMO_ENABLED", "false")
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers=_headers("demo_stale")).status_code == 403
        monkeypatch.setenv("ASSISTANT_CROWD_DEMO_ENABLED", "true")
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers={"X-Mock-Scenario": "demo_stale"}).status_code == 403
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers={**_headers("demo_stale"), "X-Crowd-Recheck-Token": "wrong"}).status_code == 403
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers={**_headers("demo_stale"), "X-Crowd-Demo-Request-ID": "other"}).status_code == 403
        monkeypatch.setenv("APP_ENV", "production")
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers=_headers("demo_stale")).status_code == 403
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.setenv("CROWD_PROVIDER", "real")
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers=_headers("demo_stale")).status_code == 403
        monkeypatch.setenv("CROWD_PROVIDER", "mock")
        assert client.get("/api/v1/festivals/fst_000002/crowd",
                          headers=_headers("demo_stale")).status_code == 403
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd?recheck=true",
                          headers=_headers("demo_fresh")).status_code == 200
        assert client.get(f"/api/v1/festivals/{FESTIVAL}/crowd",
                          headers=_headers("demo_fresh")).status_code == 403


@pytest.mark.parametrize("scenario,expected_calls,recovered", [
    ("recovered", 2, True), ("failed", 2, False), ("repeated", 2, False),
])
def test_a06_demo_rechecks_only_crowd(configured, monkeypatch, scenario, expected_calls, recovered):
    monkeypatch.setenv("ASSISTANT_CROWD_DEMO_SCENARIO", scenario)
    calls = []
    completions = []

    def complete(_client, _url, _headers, _model, messages, *, tools=True):
        completions.append(messages)
        return {"tool_calls": [{"id": "crowd", "type": "function", "function": {
            "name": "get_crowd", "arguments": json.dumps({"festival_id": FESTIVAL}),
        }}]}

    monkeypatch.setattr(festival_agent, "_completion", complete)
    monkeypatch.setattr(festival_agent, "generate_crowd_reflection",
                        lambda *_args, **_kwargs: {"decision": "recheck", "reason": "stale"})
    with TestClient(app) as client:
        def transport(request, timeout_s):
            target = urlsplit(request.full_url)
            calls.append((target.path, target.query, {key.lower(): value for key, value in request.header_items()}))
            response = client.get(target.path + (f"?{target.query}" if target.query else ""),
                                  headers=dict(request.header_items()))
            return response.status_code, response.headers, response.json()

        monkeypatch.setattr(festival_agent, "ToolExecutor",
                            lambda base_url, allowed, **kwargs: ToolExecutor(
                                base_url, FESTIVAL_TOOLS, transport=transport, **kwargs))
        result = get_runner().run(RunInput("run_123456", AssistantRequest(
            request_id=REQUEST_ID, message="주변 혼잡도 알려줘",
            context=AssistantContext(festival_id=FESTIVAL),
        )), lambda _: None)

    assert len(calls) == expected_calls
    assert calls[0][1] == "" and calls[1][1] == "recheck=true"
    assert calls[0][2]["x-mock-scenario"] == "demo_stale"
    assert calls[1][2]["x-mock-scenario"] == {"recovered": "demo_fresh", "failed": "demo_source_error", "repeated": "demo_stale"}[scenario]
    assert all(call[2].get("x-crowd-recheck-token") == TOKEN for call in calls)
    assert result.is_mock is True and "시연용 모의 데이터" in result.answer
    assert len(completions) == 1
    if recovered:
        assert "혼잡은" in result.answer and "확인할 수 없습니다" not in result.answer
    else:
        assert "확인할 수 없습니다" in result.answer and "보통" not in result.answer
