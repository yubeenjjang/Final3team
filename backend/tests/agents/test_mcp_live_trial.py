import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
from threading import Thread

import httpx2
import pytest

from agents.mcp_tools.live_trial import checked_weather, compare, main
from agents.mcp_tools.trial_limits import TrialStopped


def observation():
    stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return {"festival_id": "fst_000001", "is_mock": False, "source": "kma", "status": "ok",
            "observed_at": stamp, "data": {"observed_at": stamp, "temperature_c": 3,
            "precipitation_mm": 0, "precipitation_type": "none",
            "forecast": {"status": "unavailable"}}}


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


def tool_factory(calls, *, mock=False, body=None):
    weather = observation() if body is None else body
    class Weather:
        def execute(self, name, args, **kwargs):
            calls.append((name, args))
            return {"ok": True, "is_mock": mock, "data": deepcopy(weather)}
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


@pytest.mark.parametrize("field,value", [
    ("status", "unavailable"), ("status", "stale"), ("status", "unverified"),
    ("status", "unsupported"), ("data", None), ("source", ""), ("source", "other"),
    ("festival_id", "fst_999999"), ("observed_at", None),
    ("observed_at", "2026-12-21T12:00:00"), ("is_mock", True),
])
def test_invalid_observation_stops_before_answer_or_second_arm(settings, field, value):
    body = observation()
    body[field] = value
    model, tools = Model(), []
    result = compare("fst_000001", post=model, executor_factory=tool_factory(tools, body=body))
    assert result["status"] == "stopped"
    assert len(tools) == 1 and len(model.calls) == 2
    assert len(result["arms"]) == 1 and "answer_sha256" not in result["arms"][0]
    assert result["arms"][0]["weather_validation"]


@pytest.mark.parametrize("age,accepted", [(7200, True), (7201, False), (-1, False)])
def test_freshness_boundaries_use_service_two_hour_contract(age, accepted):
    now = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
    body = observation()
    body["observed_at"] = body["data"]["observed_at"] = (now - timedelta(seconds=age)).isoformat()
    result = {"ok": True, "is_mock": False, "data": body}
    if accepted:
        assert checked_weather(result, "fst_000001", now=now)["source"] == "kma"
    else:
        with pytest.raises(TrialStopped, match="not_current"):
            checked_weather(result, "fst_000001", now=now)


@pytest.mark.parametrize("field,value", [("temperature_c", None), ("temperature_c", float("nan")),
    ("temperature_c", True), ("precipitation_mm", -1), ("precipitation_type", "unknown"),
    ("observed_at", "invalid")])
def test_bad_measurements_are_rejected(field, value):
    body = observation()
    body["data"][field] = value
    with pytest.raises(TrialStopped):
        checked_weather({"ok": True, "is_mock": False, "data": body}, "fst_000001")


def test_invalid_second_arm_is_not_reported_as_completed_comparison(settings):
    good = observation()
    calls = []

    class Weather:
        def execute(self, name, args, **kwargs):
            calls.append(name)
            body = deepcopy(good)
            if len(calls) == 2:
                body["status"] = "unavailable"
            return {"ok": True, "is_mock": False, "data": body}

    result = compare("fst_000001", post=Model(), executor_factory=lambda *args: Weather())
    assert result["status"] == "stopped" and len(calls) == 2
    assert "answer_sha256" in result["arms"][0]
    assert "answer_sha256" not in result["arms"][1]
    assert "same_weather_snapshot" not in result


def test_top_level_and_nested_observation_times_must_match():
    body = observation()
    body["data"]["observed_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with pytest.raises(TrialStopped, match="timestamp_mismatch"):
        checked_weather({"ok": True, "is_mock": False, "data": body}, "fst_000001")


@pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="MCP SDK required for stdio test")
def test_comparison_uses_real_http_and_mcp_stdio_with_fixture_weather(settings, monkeypatch):
    """Only the transport is real; this is NOT a live weather/model result."""
    calls = []
    weather = observation()
    weather["test_fixture"] = "transport_test_fixture"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            # Exercise the success arm. The body is explicitly a test fixture.
            self.send_header("X-Mock", "false")
            self.end_headers()
            self.wfile.write(json.dumps(weather).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_BASE", f"http://127.0.0.1:{server.server_port}/api/v1")
    try:
        model = Model()
        result = compare("fst_000001", post=model)
        assert result["status"] == "completed", result
        assert result["same_weather_snapshot"] is True
        assert result["model_attempts"] == 5 and result["weather_attempts"] == 2
        assert calls == ["/api/v1/festivals/fst_000001/weather"] * 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
