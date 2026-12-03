"""The production assistant path must recheck stale crowd evidence safely."""

import json
from datetime import datetime, timedelta, timezone

from agents import festival_agent
from api.jobs.assistant_runner import RunInput, get_runner
from api.schemas.assistant import AssistantContext, AssistantRequest

FESTIVAL = "fst_123456"


def _job():
    return RunInput("run_123456", AssistantRequest(
        request_id="crowd-entry-001", message="지금 축제 주변 혼잡 어때?",
        context=AssistantContext(festival_id=FESTIVAL),
    ))


def _response(minutes_old):
    return {"ok": True, "is_mock": False, "data": {
        "festival_id": FESTIVAL, "status": "stale" if minutes_old > 45 else "ok",
        "source": "seoul_citydata", "coverage": {"scope": "seoul_only", "supported": True},
        "areas": [{"area_code": "POI091", "area_name": "남산공원", "congest_level": "매우 혼잡" if minutes_old > 45 else "여유",
                   "observed_at": (datetime.now(timezone.utc) - timedelta(minutes=minutes_old)).isoformat()}],
    }}


def _run(monkeypatch, responses, *, token=True):
    monkeypatch.delenv("ASSISTANT_FESTIVAL_RUNNER", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    if token:
        monkeypatch.setenv("CROWD_RECHECK_TOKEN", "test-only")
    else:
        monkeypatch.delenv("CROWD_RECHECK_TOKEN", raising=False)
    calls = []
    prompts = []

    class FakeExecutor:
        def __init__(self, *_args, **_kwargs):
            pass

        def execute(self, name, args):
            calls.append((name, dict(args)))
            return responses.pop(0)

    def complete(_client, _url, _headers, _model, messages, *, tools=True):
        prompts.append(messages)
        if len(prompts) == 1:
            return {"tool_calls": [{"id": "call_crowd", "type": "function", "function": {
                "name": "get_crowd", "arguments": json.dumps({"festival_id": FESTIVAL}),
            }}]}
        return {"content": "현재 확인된 혼잡 정보입니다."}

    monkeypatch.setattr(festival_agent, "ToolExecutor", FakeExecutor)
    monkeypatch.setattr(festival_agent, "_completion", complete)
    monkeypatch.setattr(festival_agent, "generate_crowd_reflection",
                        lambda *_args, **_kwargs: {"decision": "recheck", "reason": "stale"})
    result = get_runner().run(_job(), lambda _: None)
    tool_message = next(item for item in prompts[-1] if item["role"] == "tool")
    return result, calls, json.loads(tool_message["content"])


def test_default_worker_runner_rechecks_stale_crowd_once(monkeypatch):
    result, calls, tool_result = _run(monkeypatch, [_response(50), _response(5)])
    assert calls == [("get_crowd", {"festival_id": FESTIVAL}),
                     ("get_crowd", {"festival_id": FESTIVAL, "recheck": True})]
    assert tool_result["data"]["status"] == "ok"
    assert "여유" in tool_result["data"]["answer"]
    assert "매우 혼잡" not in json.dumps(tool_result, ensure_ascii=False)
    assert len(result.used_tools) == 2


def test_still_stale_never_reaches_answer_model(monkeypatch):
    result, calls, tool_result = _run(monkeypatch, [_response(50), _response(49)])
    assert len(calls) == 2
    assert tool_result["data"]["status"] == "unavailable"
    assert "매우 혼잡" not in json.dumps(tool_result, ensure_ascii=False)
    assert len(result.used_tools) == 2


def test_without_recheck_token_stale_value_is_withheld(monkeypatch):
    _, calls, tool_result = _run(monkeypatch, [_response(50)], token=False)
    assert len(calls) == 1
    assert tool_result["data"]["status"] == "unavailable"
    assert "매우 혼잡" not in json.dumps(tool_result, ensure_ascii=False)
