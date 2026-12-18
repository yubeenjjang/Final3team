import json

import httpx2
import pytest

from agents.mcp_tools.live_trial import compare, main


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "example")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_BASE", "http://example.test/api/v1")
    monkeypatch.setenv("ASSISTANT_ALLOW_MOCK_DATA", "false")


class Model:
    def __init__(self, *, status=200, tool="get_weather", usage=True):
        self.calls = []
        self.status, self.tool, self.usage = status, tool, usage

    def __call__(self, payload):
        self.calls.append(payload)
        if len(self.calls) in (2, 4):
            message = {"content": None, "tool_calls": [{"id": "call_weather", "type": "function",
                "function": {"name": self.tool, "arguments": json.dumps({"festival_id": "fst_000001"})}}]}
        else:
            message = {"content": "날씨를 확인했습니다."}
        body = {"model": "gpt-4o-mini-2024-07-18", "choices": [{"message": message}]}
        if self.usage:
            body["usage"] = {"prompt_tokens": 100, "completion_tokens": 10}
        return httpx2.Response(self.status, json=body,
                              request=httpx2.Request("POST", "https://example.test/model"))


def tool_factory(calls, *, mock=False):
    class Weather:
        def execute(self, name, args, **kwargs):
            calls.append((name, args))
            return {"ok": True, "is_mock": mock, "data": {"status": "ok", "temperature": 3}}
    return lambda arm, base: Weather()


def test_existing_runner_completes_both_arms_and_counts_usage(settings):
    model, tools = Model(), []
    result = compare("fst_000001", post=model, executor_factory=tool_factory(tools))
    assert result["status"] == "completed"
    assert result["model_attempts"] == 5 and result["weather_attempts"] == 2
    assert result["input_tokens"] == 500 and result["output_tokens"] == 50
    assert result["same_weather_snapshot"] is True
    assert len(tools) == 2
    assert "날씨를 확인했습니다" not in json.dumps(result, ensure_ascii=False)


def test_failed_preflight_prevents_tools_and_workload(settings):
    model, tools = Model(status=404), []
    result = compare("fst_000001", post=model, executor_factory=tool_factory(tools))
    assert result["status"] == "stopped" and not tools
    assert result["model_attempts"] == 1 and result["model_calls"][0]["http_status"] == 404


def test_missing_usage_stops_after_first_call(settings):
    model, tools = Model(usage=False), []
    result = compare("fst_000001", post=model, executor_factory=tool_factory(tools))
    assert result["status"] == "stopped" and not tools and len(model.calls) == 1


def test_non_weather_tool_is_not_executed(settings):
    tools = []
    result = compare("fst_000001", post=Model(tool="get_crowd"), executor_factory=tool_factory(tools))
    assert result["status"] == "stopped" and not tools


def test_mock_weather_is_not_used_for_live_comparison(settings):
    model, tools = Model(), []
    result = compare("fst_000001", post=model, executor_factory=tool_factory(tools, mock=True))
    assert result["status"] == "stopped" and len(tools) == 1 and len(model.calls) == 2


def test_cli_without_explicit_execution_flag_never_starts(monkeypatch, tmp_path):
    target = tmp_path / "result.json"
    monkeypatch.setattr("sys.argv", ["trial", "--festival-id", "fst_000001", "--output", str(target)])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2 and not target.exists()
