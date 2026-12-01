from types import SimpleNamespace

import httpx2
import pytest

from agents import festival_agent
from api.schemas.assistant import AssistantRequest


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def response(body, status=200):
    request = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
    return httpx2.Response(status, request=request, json=body)


def test_run_calls_configured_openai_model_without_exposing_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    fake = FakeClient(response({"choices": [{"message": {"content": "축제 탭에서 확인해 주세요."}}]}))
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake)
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-001",
        message="이번 주말 축제 추천해줘",
        reference_date="2026-12-01",
    ))
    steps = []

    result = festival_agent.run(job, steps.append)

    assert result == {"answer": "축제 탭에서 확인해 주세요.", "is_mock": False}
    assert steps == ["supervisor", "festival"]
    url, options = fake.calls[0]
    assert url == "https://api.openai.com/v1/chat/completions"
    assert options["json"]["model"] == "gpt-4o-mini"
    assert options["headers"]["Authorization"] == "Bearer test-secret-key"
    assert "test-secret-key" not in str(options["json"])
    assert "기준 날짜: 2026-12-01" in options["json"]["messages"][1]["content"]


def test_run_requires_api_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    job = SimpleNamespace(query=AssistantRequest(request_id="assistant-test-002", message="축제 알려줘"))

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        festival_agent.run(job, lambda _: None)


def test_run_propagates_http_status_for_worker_retry_policy(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    fake = FakeClient(response({"error": {"message": "busy"}}, status=503))
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake)
    job = SimpleNamespace(query=AssistantRequest(request_id="assistant-test-003", message="축제 알려줘"))

    with pytest.raises(httpx2.HTTPStatusError):
        festival_agent.run(job, lambda _: None)
