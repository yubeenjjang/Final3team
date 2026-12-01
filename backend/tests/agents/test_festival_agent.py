from types import SimpleNamespace

import httpx2
import pytest

from agents import festival_agent
from api.schemas.assistant import AssistantRequest


class FakeClient:
    def __init__(self, response):
        self.responses = response if isinstance(response, list) else [response]
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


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

    assert result == {"answer": "축제 탭에서 확인해 주세요.", "used_tools": [], "is_mock": False}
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


def test_weekend_dates_are_calculated_by_code_not_the_model():
    assert festival_agent._weekend("2026-12-01") == ("2026-12-05", "2026-12-06")
    assert festival_agent._normalize_tool_args(
        "search_festivals",
        {"date_from": "2023-10-14", "date_to": "2023-10-15", "status": "ongoing"},
        "이번 주말에 하는 축제 알려줘",
        "2026-12-01",
    ) == {
        "date_from": "2026-12-05",
        "date_to": "2026-12-06",
        "status": "ongoing,upcoming",
        "page_size": 5,
    }


def test_answer_removes_markdown_that_the_chat_ui_does_not_render():
    assert festival_agent._answer({
        "content": "**광화문 축제** [자세히](https://example.test) ![사진](https://example.test/a.jpg)",
    }) == "광화문 축제 자세히"


def test_run_uses_festival_search_result_to_answer(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    responses = [
        response({"choices": [{"message": {
            "content": None,
            "tool_calls": [{
                "id": "call_search",
                "type": "function",
                "function": {
                    "name": "search_festivals",
                    "arguments": '{"status":"ongoing","page_size":5}',
                },
            }],
        }}]}),
        response({"choices": [{"message": {
            "content": "현재 열리는 축제는 청계천의 빛이며 청계광장에서 진행돼요.",
        }}]}),
    ]
    fake_client = FakeClient(responses)
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)

    class FakeExecutor:
        def execute(self, name, args):
            assert name == "search_festivals"
            assert args == {"status": "ongoing", "page_size": 5}
            return {
                "ok": True,
                "data": {"items": [{
                    "festival_id": "fst_light", "name": "청계천의 빛",
                    "venue_name": "청계광장", "start_date": "2026-12-11", "end_date": "2026-12-31",
                }]},
                "is_mock": False,
            }

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args, **_kwargs: FakeExecutor())
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-search", message="지금 열리는 지역 축제 알려줘", reference_date="2026-12-01",
    ))

    result = festival_agent.run(job, lambda _: None)

    assert "청계천의 빛" in result["answer"]
    assert result["used_tools"] == [{"tool": "search_festivals", "ok": True, "error_code": None}]
    assert result["is_mock"] is False
    assert "tools" in fake_client.calls[0][1]["json"]
    tool_message = fake_client.calls[1][1]["json"]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert "청계광장" in tool_message["content"]


def test_run_does_not_present_mock_festival_data_as_real(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    monkeypatch.delenv("ASSISTANT_ALLOW_MOCK_DATA", raising=False)
    fake_client = FakeClient(response({"choices": [{"message": {
        "content": None,
        "tool_calls": [{
            "id": "call_search",
            "type": "function",
            "function": {"name": "search_festivals", "arguments": "{}"},
        }],
    }}]}))
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)

    class FakeExecutor:
        def execute(self, _name, _args):
            return {
                "ok": True,
                "data": {"items": [{"name": "모의 축제"}]},
                "is_mock": True,
            }

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args, **_kwargs: FakeExecutor())
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-mock-guard", message="이번 주말 축제 알려줘",
        reference_date="2026-12-01",
    ))

    result = festival_agent.run(job, lambda _: None)

    assert "모의 정보는 답변에 사용하지 않았습니다" in result["answer"]
    assert "모의 축제" not in result["answer"]
    assert result["is_mock"] is False
    assert len(fake_client.calls) == 1


def test_run_propagates_http_status_for_worker_retry_policy(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    fake = FakeClient(response({"error": {"message": "busy"}}, status=503))
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake)
    job = SimpleNamespace(query=AssistantRequest(request_id="assistant-test-003", message="축제 알려줘"))

    with pytest.raises(httpx2.HTTPStatusError):
        festival_agent.run(job, lambda _: None)
