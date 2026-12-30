import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from agents import festival_agent
from api.schemas.assistant import AssistantRequest
from api.schemas.festivals import FestivalQuery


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


def test_run_includes_previous_turns_before_the_follow_up(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    fake = FakeClient(response({"choices": [{"message": {"content": "가장 가까운 곳은 A병원이에요."}}]}))
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake)
    job = SimpleNamespace(
        query=AssistantRequest(
            request_id="assistant-history-001",
            message="그중 가장 가까운 곳은 어디야?",
            reference_date="2026-12-01",
        ),
        history=(("청계천의 빛 주변 응급실 알려줘", "A병원과 B병원이 있어요."),),
    )

    festival_agent.run(job, lambda _: None)

    messages = fake.calls[0][1]["json"]["messages"]
    assert [message["role"] for message in messages] == ["system", "user", "assistant", "user"]
    assert messages[1]["content"] == "청계천의 빛 주변 응급실 알려줘"
    assert messages[2]["content"] == "A병원과 B병원이 있어요."
    assert "그중 가장 가까운 곳은 어디야?" in messages[3]["content"]


def test_run_requires_api_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    job = SimpleNamespace(query=AssistantRequest(request_id="assistant-test-002", message="축제 알려줘"))

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        festival_agent.run(job, lambda _: None)


def test_weekend_dates_are_calculated_by_code_not_the_model():
    assert festival_agent._weekend("2026-12-01") == ("2026-12-05", "2026-12-06")
    assert festival_agent._normalize_tool_args(
        "search_festivals",
        {"region": "서울", "date_from": "2023-10-14", "date_to": "2023-10-15", "status": "ongoing"},
        "이번 주말 서울 축제 알려줘",
        "2026-12-01",
    ) == {
        "region": "SEOUL",
        "date_from": "2026-12-05",
        "date_to": "2026-12-06",
        "status": "ongoing,upcoming",
        "page_size": 5,
    }


@pytest.mark.parametrize(("question", "region", "status"), [
    ("이번 주 서울 축제 알려줘", "SEOUL", "ongoing,upcoming"),
    ("서울에서 이번주에 하는 축제 뭐 있어?", "SEOUL", "ongoing,upcoming"),
    ("이번 주 서울 진행 중인 축제", "SEOUL", "ongoing"),
    ("이번 주 축제 추천해줘", "ALL", "ongoing,upcoming"),
])
def test_weekly_search_uses_remaining_days_in_korean_calendar_week(question, region, status):
    args = festival_agent._weekly_search_args(question, "2026-12-29")
    assert args == {
        "region": region, "status": status, "date_from": "2026-12-29", "date_to": "2027-01-03",
        "sort": "name", "page_size": 100,
    }
    assert FestivalQuery.model_validate(args).sort == "name"


@pytest.mark.parametrize("question", [
    "이번 주말 서울 축제 알려줘",
    "이번 주 서울 축제 추천해주고 날씨도 알려줘",
    "이번 주 청계천의 빛 축제 알려줘",
])
def test_weekly_list_preserves_existing_routing_for_other_questions(question):
    assert festival_agent._weekly_search_args(question, "2026-12-29") is None


def test_weekly_festival_answer_shows_soon_ending_festivals_from_sorted_api_page(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    fake_client = FakeClient([])
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)
    long_exhibits = [
        {"festival_id": f"fst_exhibit_{index}", "name": f"장기 전시 {index}", "start_date": "2026-09-01",
         "end_date": "2026-12-31", "event_status": "ongoing"}
        for index in range(12)
    ]
    short_festivals = [
        {"festival_id": "fst_ddp", "name": "서울라이트 DDP 겨울", "start_date": "2026-12-19",
         "end_date": "2026-12-31", "event_status": "ongoing"},
        {"festival_id": "fst_cheonggye", "name": "청계천의 빛", "start_date": "2026-12-11",
         "end_date": "2026-12-31", "event_status": "ongoing"},
    ]
    calls = []

    def transport(request, _):
        query = parse_qs(urlsplit(request.full_url).query)
        calls.append(query)
        festivals = long_exhibits + short_festivals
        sort_field = "end_date" if query.get("sort") == ["name"] else "start_date"
        items = sorted(festivals, key=lambda item: item[sort_field])[:int(query["page_size"][0])]
        return 200, {}, {"items": items, "total": len(festivals), "is_mock": False}

    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-weekly-seoul",
        message="이번 주 서울 축제 알려줘",
        reference_date="2026-12-29",
    ))
    result = festival_agent.run(
        job, lambda _: None,
        tool_executor_factory=lambda *args: festival_agent.ToolExecutor(*args, transport=transport),
    )

    assert calls == [{
        "region": ["SEOUL"], "status": ["ongoing,upcoming"], "sort": ["name"], "page_size": ["100"],
        "date_from": ["2026-12-29"], "date_to": ["2027-01-03"],
    }]
    lines = result["answer"].splitlines()
    assert "서울라이트 DDP 겨울" in lines[1]
    assert "청계천의 빛" in lines[2]
    assert "장기 전시" in lines[3]
    assert len(lines) == 6
    assert result["used_tools"] == [{"tool": "search_festivals", "ok": True, "error_code": None}]
    assert fake_client.calls == []


@pytest.mark.parametrize(("region", "code"), [
    (" 서울특별시 ", "SEOUL"), ("busan", "BUSAN"), ("부산광역시", "BUSAN"),
    ("경기도", "GYEONGGI"), ("강원특별자치도", "GANGWON"), ("전국", "ALL"),
])
def test_search_region_normalizes_to_a_valid_api_code(region, code):
    args = festival_agent._normalize_tool_args("search_festivals", {"region": region}, "축제 알려줘", None)
    assert FestivalQuery.model_validate(args).region == code


@pytest.mark.parametrize("message", [
    "현재 서울에서 진행 중인 축제 알려줘",
    "현재 열리는 서울 축제 알려줘",
    "지금 열리는 축제 뭐야?",
])
def test_current_festival_wording_forces_ongoing_status(message):
    args = festival_agent._normalize_tool_args(
        "search_festivals", {"region": "서울"}, message, "2026-12-01",
    )
    assert args == {"region": "SEOUL", "status": "ongoing"}


def test_ongoing_search_result_drops_festivals_ended_before_reference_date():
    result = {
        "ok": True,
        "data": {
            "items": [
                {
                    "festival_id": "fst_ended",
                    "name": "서울라이트 광화문",
                    "start_date": "2025-12-12",
                    "end_date": "2026-01-04",
                    # 저장 상태가 잘못되어 있어도 날짜를 우선한다.
                    "event_status": "ongoing",
                },
                {
                    "festival_id": "fst_current",
                    "name": "현재 축제",
                    "start_date": "2026-11-20",
                    "end_date": "2026-12-31",
                    "event_status": "ongoing",
                },
            ],
            "total": 2,
        },
    }

    filtered = festival_agent._filter_search_result(
        result, {"status": "ongoing"}, "2026-12-01",
    )

    assert [item["festival_id"] for item in filtered["data"]["items"]] == ["fst_current"]
    assert filtered["data"]["total"] == 1


@pytest.mark.parametrize("query", [
    "청계천의 빛 축제", "청계천의 빛 페스티벌", "청계천의빛 축제",
])
def test_run_retries_empty_title_search_then_fetches_crowd_and_toilets(monkeypatch, query):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    festival_id = "fst_01M835BMB1QD1DFYQEN3GR8FVK"
    search = {"region": "서울특별시", "q": query, "page_size": 5}
    crowd = {"festival_id": festival_id}
    facilities = {"festival_id": festival_id, "category": "toilet"}
    answer = "청계천의 빛 주변은 혼잡도 보통이며 광화문우체국 화장실을 이용할 수 있어요."
    messages = [
        {"tool_calls": [{
            "id": f"call_{name}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
        }]}
        for name, args in [("search_festivals", search), ("get_crowd", crowd), ("get_facilities", facilities)]
    ]
    fake_client = FakeClient([
        response({"choices": [{"message": message}]})
        for message in [*messages, {"content": answer}]
    ])
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)
    calls = []
    results = iter([
        {"items": []},
        {"items": [{"festival_id": festival_id, "name": "청계천의 빛"}]},
        {"areas": [{"congest_level": "보통"}]},
        {"items": [{"name": "광화문우체국 화장실"}]},
    ])

    def record_call(name, args):
        calls.append((name, args))
        return {"ok": True, "data": next(results)}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args: SimpleNamespace(execute=record_call))
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-light", message="청계천의 빛 혼잡도·화장실 알려줘",
    ))

    result = festival_agent.run(job, lambda _: None)
    assert result["answer"] == answer
    assert calls == [
        ("search_festivals", {**search, "region": "SEOUL"}),
        ("search_festivals", {
            **search, "region": "SEOUL",
            "q": re.sub(r"(?:축제|페스티벌)$", "", query).strip(),
        }),
        ("get_crowd", crowd), ("get_facilities", facilities),
    ]
    assert [tool["tool"] for tool in result["used_tools"]] == [
        "search_festivals", "search_festivals", "get_crowd", "get_facilities",
    ]
    tool_results = [
        json.loads(message["content"])["data"]
        for message in fake_client.calls[-1][1]["json"]["messages"] if message["role"] == "tool"
    ]
    assert tool_results == [
        {"items": [{"festival_id": festival_id, "name": "청계천의 빛"}]},
        {"areas": [{"congest_level": "보통"}]},
        {"items": [{"name": "광화문우체국 화장실"}]},
    ]


def test_run_requires_selection_instead_of_using_first_search_result_for_crowd(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    first_id = "fst_first"
    messages = [
        {"tool_calls": [{
            "id": "call_search", "type": "function",
            "function": {"name": "search_festivals", "arguments": '{"status":"ongoing"}'},
        }]},
        {"tool_calls": [{
            "id": "call_crowd", "type": "function",
            "function": {"name": "get_crowd", "arguments": json.dumps({"festival_id": first_id})},
        }]},
    ]
    fake_client = FakeClient([
        response({"choices": [{"message": message}]}) for message in messages
    ])
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)
    calls = []

    def execute(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"items": [
            {
                "festival_id": first_id, "name": "첫 번째 축제",
                "start_date": "2026-11-20", "end_date": "2026-12-20", "event_status": "ongoing",
            },
            {
                "festival_id": "fst_second", "name": "두 번째 축제",
                "start_date": "2026-11-25", "end_date": "2026-12-31", "event_status": "ongoing",
            },
        ]}}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args: SimpleNamespace(execute=execute))
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-selection", message="지금 축제장 혼잡도 어때?",
        reference_date="2026-12-01",
    ))

    result = festival_agent.run(job, lambda _: None)

    assert calls == [("search_festivals", {"status": "ongoing"})]
    assert "축제를 먼저 선택" in result["answer"]
    assert "첫 번째 축제" in result["answer"] and "두 번째 축제" in result["answer"]
    assert [tool["tool"] for tool in result["used_tools"]] == ["search_festivals"]


def test_exact_festival_search_preserves_verified_selection(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    fake_client = FakeClient([
        response({"choices": [{"message": {"tool_calls": [{
            "id": "call_search", "type": "function",
            "function": {"name": "search_festivals", "arguments": '{"q":"청계천의 빛"}'},
        }]}}]}),
        response({"choices": [{"message": {"content": "청계천의 빛 축제를 찾았습니다."}}]}),
    ])
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)

    def execute(name, args):
        return {"ok": True, "data": {"items": [
            {"festival_id": "fst_light", "name": "청계천의 빛"},
            {"festival_id": "fst_other", "name": "다른 축제"},
        ]}}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args: SimpleNamespace(execute=execute))
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-exact-selection", message="청계천의 빛 축제 알려줘",
    ))

    result = festival_agent.run(job, lambda _: None)

    assert result["selected_festival_id"] == "fst_light"
    assert result["is_mock"] is False


def test_run_enforces_four_actual_tool_calls_including_empty_search_retries(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    messages = [
        {"tool_calls": [{
            "id": f"call_search_{index}", "type": "function",
            "function": {"name": "search_festivals", "arguments": json.dumps({"q": f"없는{index} 축제"})},
        }]}
        for index in range(3)
    ]
    fake_client = FakeClient([
        response({"choices": [{"message": message}]}) for message in messages
    ])
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)
    calls = []

    def execute(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"items": []}}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args: SimpleNamespace(execute=execute))
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-test-budget", message="없는 축제를 찾아줘",
    ))

    result = festival_agent.run(job, lambda _: None)

    assert len(calls) == festival_agent.MAX_TOOL_CALLS == 4
    assert len(result["used_tools"]) == 4
    assert all(tool["tool"] == "search_festivals" for tool in result["used_tools"])
    assert "질문 범위를 줄여" in result["answer"]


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
                    "venue_name": "청계광장", "start_date": "2026-11-20", "end_date": "2026-12-31",
                    "event_status": "ongoing",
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


def test_selected_festival_weather_uses_weather_tool_and_answers(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    responses = [
        response({"choices": [{"message": {
            "content": None,
            "tool_calls": [{
                "id": "call_weather",
                "type": "function",
                "function": {"name": "get_weather", "arguments": '{"festival_id":"fst_000001"}'},
            }],
        }}]}),
        response({"choices": [{"message": {
            "content": "현재 7도이고 맑아요. 비 예보는 없어요.",
        }}]}),
    ]
    fake_client = FakeClient(responses)
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)

    class FakeExecutor:
        def execute(self, name, args):
            assert name == "get_weather"
            assert args == {"festival_id": "fst_000001"}
            return {
                "ok": True,
                "data": {
                    "observed_at": "2026-12-01T15:00:00+09:00",
                    "temperature_c": 7,
                    "sky": "맑음",
                    "precipitation": "없음",
                },
                "is_mock": False,
            }

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args, **_kwargs: FakeExecutor())
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-weather-001",
        message="지금 축제 날씨 어때?",
        context={"festival_id": "fst_000001"},
    ))

    result = festival_agent.run(job, lambda _: None)

    assert result["answer"] == "현재 7도이고 맑아요. 비 예보는 없어요."
    assert result["used_tools"] == [{"tool": "get_weather", "ok": True, "error_code": None}]
    assert "관측 시각" in festival_agent.SYSTEM_PROMPT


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


@pytest.mark.parametrize(("tool", "requested_id", "available"), [
    ("get_weather", "fst_seoul", True),
    ("get_crowd", "fst_seoul", False),
    ("get_weather", "fst_unverified", False),
])
def test_recommendation_with_extra_information_preserves_verified_candidates(
    monkeypatch, tool, requested_id, available,
):
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    question = (
        "이번 주말 축제 추천해줘 나는 서울에 있는곳으로 친구랑 갈껀데 "
        + ("날씨도 알려줘" if tool == "get_weather" else "혼잡도도 알려줘")
    )
    completion_messages = [
        {"tool_calls": [{
            "id": "search", "type": "function",
            "function": {"name": "search_festivals", "arguments": '{"region":"서울"}'},
        }]},
        {"tool_calls": [{
            "id": "extra", "type": "function",
            "function": {"name": tool, "arguments": json.dumps({"festival_id": requested_id})},
        }]},
        {"content": "서울빛 축제를 추천해요. " + (
            "토요일 예보는 맑아요." if available else "추가 정보는 확인하지 못했어요."
        )},
    ]
    fake_client = FakeClient([
        response({"choices": [{"message": message}]}) for message in completion_messages
    ])
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake_client)
    calls = []

    def execute(name, args):
        calls.append(name)
        if name == "search_festivals":
            assert args["region"] == "SEOUL"
            assert (args["date_from"], args["date_to"]) == ("2026-12-19", "2026-12-20")
            return {"ok": True, "data": {"items": [
                {"festival_id": "fst_seoul", "name": "서울빛 축제", "venue_name": "광장",
                 "start_date": "2026-12-18", "end_date": "2026-12-20"},
            ]}}
        assert args["festival_id"] == "fst_seoul"
        if available:
            return {"ok": True, "data": {"forecast": [{"date": "2026-12-19", "sky": "맑음"}]}}
        return {"ok": False, "error": {"code": "UPSTREAM_UNAVAILABLE"}}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *args, **kwargs: SimpleNamespace(execute=execute))
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-mixed-recommendation", message=question, reference_date="2026-12-17",
    ))
    result = festival_agent.run(job, lambda _: None)

    assert calls == (["search_festivals", tool] if requested_id == "fst_seoul" else ["search_festivals"])
    assert "서울빛 축제를 추천" in result["answer"]
    assert "축제를 먼저 선택" not in result["answer"]
    assert "selected_festival_id" not in result
    tool_result = json.loads(fake_client.calls[-1][1]["json"]["messages"][-1]["content"])
    if available:
        assert tool_result["data"]["forecast"][0]["sky"] == "맑음"
    else:
        assert tool_result["ok"] is False
        assert "추가 정보는 확인하지 못했어요" in result["answer"]


def test_emergency_in_mixed_recommendation_skips_festival_lookup(monkeypatch):
    from agents.rag.assistant_chat import run_with_knowledge

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")

    def unexpected_lookup(*args):
        pytest.fail("긴급 안내 전에 축제를 조회했습니다.")

    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-emergency-recommendation",
        message="이번 주말 서울 축제 추천해줘. 지금 인파에 떠밀려서 빠져나가기 어렵고 숨이 막혀요.",
    ))
    result = run_with_knowledge(job, unexpected_lookup, SimpleNamespace(run=unexpected_lookup))
    assert "119" in result.answer
    assert not result.used_tools


def test_named_weekend_weather_and_followup_keep_verified_festival(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-weather-key")
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    calls = []

    def execute(tool, args):
        calls.append((tool, args))
        if tool == "search_festivals":
            return {"ok": True, "data": {"items": [{"festival_id": "fst_000001", "name": "페인터즈"}]}}
        return {"ok": True, "data": {"data": {"forecast": {"status": "ok", "items": [
            {"forecast_at": "2026-12-18T12:00:00+09:00", "temperature_c": 42, "precipitation_type": "none"},
            {"forecast_at": "2026-12-19T12:00:00+09:00", "temperature_c": 3, "precipitation_type": "none"},
        ]}}}}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args: SimpleNamespace(execute=execute))
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: pytest.fail("verified weather needs no model call"))
    first = AssistantRequest(request_id="weekend-painters", reference_date="2026-12-17",
                             message="페인터즈 축제를 갈건데 주말 날씨와 축제에 가서 주의사항을 알려줘")
    answer = festival_agent.run(SimpleNamespace(query=first), lambda _: None)
    assert answer["selected_festival_id"] == "fst_000001"
    assert "3°C" in answer["answer"] and "42" not in answer["answer"]
    assert "2026-12-20 예보는 아직 확인할 수 없어요" in answer["answer"]

    followup = AssistantRequest(request_id="weekend-followup", reference_date="2026-12-17",
                                message="주말날씨 알려줘", context={"festival_id": answer["selected_festival_id"]})
    assert festival_agent.run(SimpleNamespace(query=followup), lambda _: None)["answer"] == answer["answer"]
    assert calls == [
        ("search_festivals", {"q": "페인터즈", "page_size": 10}),
        ("get_weather", {"festival_id": "fst_000001"}),
        ("get_weather", {"festival_id": "fst_000001"}),
    ]


def test_weekend_crowd_request_does_not_present_current_crowd_as_forecast(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-crowd-key")
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: FakeClient(
        response({"choices": [{"message": {"tool_calls": [{
            "id": "search", "type": "function",
            "function": {"name": "search_festivals", "arguments": '{"region":"서울"}'},
        }]}}]}),
    ))

    def execute(tool, args):
        assert tool == "search_festivals"
        assert (args["date_from"], args["date_to"]) == ("2026-12-19", "2026-12-20")
        return {"ok": True, "data": {"items": [
            {"festival_id": "fst_000001", "name": "서울빛 축제", "start_date": "2026-12-19",
             "end_date": "2026-12-20", "venue_name": "광장"},
        ]}}

    monkeypatch.setattr(festival_agent, "ToolExecutor", lambda *_args: SimpleNamespace(execute=execute))
    query = AssistantRequest(request_id="weekend-crowd", reference_date="2026-12-17",
                             message="서울에 축제를 추천해주고 주말에 혼잡도를 알려줘")
    result = festival_agent.run(SimpleNamespace(query=query), lambda _: None)
    assert "서울빛 축제" in result["answer"]
    assert "주말 혼잡도 예보는 확인할 수 없어요" in result["answer"]
