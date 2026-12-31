"""D-013 model-request contract: absent sky values must not be invented."""
import json
from copy import deepcopy
from types import SimpleNamespace

import httpx2
import pytest

from agents import festival_agent
from api.schemas.assistant import AssistantRequest


@pytest.mark.parametrize("sky", [None, "흐림"])
def test_weather_completion_keeps_source_fields_and_grounding_instruction(monkeypatch, sky):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("ASSISTANT_ALLOW_MOCK_DATA", "false")
    reading = {
        "observed_at": "2026-12-30T12:00:00+09:00", "temperature_c": 3,
        "precipitation_mm": 0, "precipitation_type": "none",
        "forecast": {"status": "unavailable"},
    }
    if sky is not None:
        reading["sky"] = sky
    calls = []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def post(self, url, **kwargs):
            payload = deepcopy(kwargs["json"])
            calls.append(payload)
            if len(calls) == 1:
                message = {"content": None, "tool_calls": [{
                    "id": "d013_weather", "type": "function", "function": {
                        "name": "get_weather", "arguments": '{"festival_id":"fst_000001"}',
                    },
                }]}
            else:
                system = payload["messages"][0]["content"]
                assert "하늘 상태는 해당 관측 또는 예보에 값이 명시된 경우에만" in system
                assert "강수 없음이나 강수량 0을 근거로" in system
                assert "다른 시각의 값으로 채우지 마세요" in system
                assert "관측 시각을 반드시 함께 안내하세요" in system
                assert "조회 시각이나 현재 시각으로 대신하지 마세요" in system
                assert "도구가 제공한 예보 대상 시각을 안내하세요" in system
                tool = json.loads(payload["messages"][-1]["content"])
                assert tool["data"]["data"] == reading
                assert ("sky" in tool["data"]["data"]) is (sky is not None)
                message = {"content": "관측 기온은 3도입니다."}
            return httpx2.Response(200, request=httpx2.Request("POST", url),
                                  json={"choices": [{"message": message}]})

    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: Client())
    class Executor:
        def execute(self, name, args):
            assert name == "get_weather" and args == {"festival_id": "fst_000001"}
            return {"ok": True, "is_mock": False, "data": {
                "festival_id": "fst_000001", "status": "ok", "source": "kma", "data": reading,
            }}
    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_, **__: Executor())
    result = festival_agent.run(SimpleNamespace(query=AssistantRequest(
        request_id="d013-contract", message="이 축제 날씨 알려줘",
        context={"festival_id": "fst_000001"},
    )), lambda _: None)
    assert result["answer"] == "관측 기온은 3도입니다."
    assert len(calls) == 2
