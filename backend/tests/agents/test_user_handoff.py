"""Offline preparation and dispatch of explicit user questions."""

import pytest

from agents.conversation_memory import ConversationMemory
from agents.roles.festival import FestivalAgent
from agents.roles.route import RouteAgent
from agents.roles.supervisor import SupervisorAgent, SupervisorResult
from agents.user_handoff import classify_a06_message, prepare_user_handoff, run_user_handoff


def test_route_preference_from_explicit_crowd_request():
    memory = ConversationMemory(festival_id=FESTIVAL)
    for message in ("혼잡 적은 귀가 경로 알려줘", "덜 붐비는 길 알려줘"):
        assert classify_a06_message(message) == "supervisor"
        request = prepare_user_handoff(message, memory)
        assert request is not None
        assert request.intent == "route"
        assert request.route_preference == "less_crowded"

    ordinary = prepare_user_handoff("일반 귀가 경로 알려줘", memory)
    assert ordinary is not None
    assert ordinary.route_preference == "fastest"


FESTIVAL = "fst_123456"
STAMP = "2026-12-09T10:00:00+09:00"


def test_route_requires_trusted_destination_and_selected_festival():
    calls = []

    def call(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"route_request_id": "rr_123456", "route_status": "queued"}}

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    no_festival = run_user_handoff(agent, "집에 가는 길 알려줘", ConversationMemory(),
                                   destination={"query": "서울역"})
    no_destination = run_user_handoff(agent, "집에 가는 길 알려줘", ConversationMemory(festival_id=FESTIVAL))
    malformed_destination = run_user_handoff(agent, "집에 가는 길 알려줘", ConversationMemory(festival_id=FESTIVAL),
                                             destination={"station": "서울역"})
    assert no_festival.outcome == no_destination.outcome == malformed_destination.outcome == "clarification_needed"
    assert calls == []

    queued = run_user_handoff(agent, "집에 가는 길 알려줘", ConversationMemory(festival_id=FESTIVAL),
                              destination={"query": "서울역"})
    assert queued.outcome == "pending"
    assert queued.route_request_id == "rr_123456"
    assert calls == [("request_return_route", {
        "festival_id": FESTIVAL, "destination": {"type": "place", "query": "서울역"},
        "travel_mode": "transit", "route_preference": "fastest",
    })]


def test_selected_coordinates_are_sent_to_a04_as_transit_place():
    calls = []

    def call(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"route_request_id": "rr_123456",
                                  "route_status": "queued"}}

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    result = run_user_handoff(
        agent, "귀가 길 알려줘", ConversationMemory(festival_id=FESTIVAL),
        destination={"lat": 37.55, "lng": 126.99},
    )
    assert result.outcome == "pending"
    assert calls == [("request_return_route", {
        "festival_id": FESTIVAL,
        "destination": {"type": "place", "lat": 37.55, "lng": 126.99},
        "travel_mode": "transit", "route_preference": "fastest",
    })]


def test_route_status_only_uses_authorized_context_id():
    calls = []

    def call(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"route_request_id": args["route_request_id"],
                                      "route_status": "ready", "completed_valid_route": True}}

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    missing = run_user_handoff(agent, "귀가 경로 상태 다시 확인해줘", ConversationMemory())
    assert missing.outcome == "clarification_needed"
    assert calls == []
    ready = run_user_handoff(agent, "귀가 경로 상태 다시 확인해줘", ConversationMemory(),
                             route_request_id="rr_123456")
    assert ready.outcome == "answered"
    assert calls == [("get_route_request_status", {"route_request_id": "rr_123456"})]


def test_status_button_with_trusted_route_id_uses_a05():
    calls = []

    def call(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"route_request_id": args["route_request_id"],
                                      "route_status": "processing"}}

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    result = run_user_handoff(agent, "상태 확인", ConversationMemory(),
                              route_request_id="rr_123456")
    assert result.outcome == "pending"
    assert calls == [("get_route_request_status", {"route_request_id": "rr_123456"})]


@pytest.mark.parametrize("message", ["날씨 알려줘", "화장실 위치 알려줘", "주차 시설 알려줘"])
def test_weather_and_facilities_use_existing_festival_runner(message):
    calls = []

    class FailingSupervisor:
        def run(self, *_):
            pytest.fail("Supervisor must not run")

    def legacy(text, memory):
        calls.append(text)
        return SupervisorResult("answered", "기존 축제 챗봇 답변", memory, "Festival")

    result = run_user_handoff(FailingSupervisor(), message, ConversationMemory(),
                              legacy_festival=legacy)
    assert result.outcome == "answered"
    assert calls == [message]


@pytest.mark.parametrize("message", ["귀가 길과 날씨 알려줘", "귀가 경로와 화장실 알려줘",
                                          "혼잡도랑 날씨 알려줘"])
def test_mixed_questions_ask_once_without_calling_either_runner(message):
    class FailingSupervisor:
        def run(self, *_):
            pytest.fail("Supervisor must not run")

    result = run_user_handoff(
        FailingSupervisor(), message, ConversationMemory(),
        legacy_festival=lambda *_: pytest.fail("legacy runner must not run"),
    )
    assert result.outcome == "clarification_needed"
    assert classify_a06_message(message) == "clarify"


def test_route_status_rejects_mismatched_response_id():
    def call(name, args):
        assert name == "get_route_request_status"
        return {"ok": True, "data": {"route_request_id": "rr_654321",
                                      "route_status": "ready", "completed_valid_route": True}}

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    result = run_user_handoff(agent, "귀가 경로 결과 확인해줘", ConversationMemory(),
                              route_request_id="rr_123456")
    assert result.outcome == "unavailable"
    assert result.route_request_id is None


@pytest.mark.parametrize("tool_response,expected_phrase", [
    ({"ok": False, "error": {"code": "FORBIDDEN"}}, "권한이 없습니다"),
    ({"ok": False, "error": {"code": "TOOL_TIMEOUT"}}, "시간이 초과"),
    ({"ok": True, "data": {"route_request_id": "rr_123456", "route_status": "unavailable",
                            "completed_valid_route": False,
                            "error": {"code": "ROUTE_NO_RESULT"}}}, "찾지 못했습니다"),
    ({"ok": True, "data": {"route_request_id": "rr_123456", "route_status": "ready",
                            "completed_valid_route": False}}, "유효한 경로를 확인할 수 없습니다"),
])
def test_route_followup_failure_never_claims_completion_or_restarts_a04(tool_response, expected_phrase):
    calls = []

    def call(name, args):
        calls.append((name, args))
        return tool_response

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    result = run_user_handoff(agent, "귀가 경로 결과 다시 확인해줘", ConversationMemory(festival_id=FESTIVAL),
                              route_request_id="rr_123456")
    assert result.outcome == "unavailable"
    assert expected_phrase in result.answer
    assert calls == [("get_route_request_status", {"route_request_id": "rr_123456"})]


@pytest.mark.parametrize("destination", [
    {"query": ""}, {"lat": 40.0, "lng": 127.0}, {"query": "서울역", "lat": 37.0, "lng": 127.0},
])
def test_invalid_destination_never_starts_route(destination):
    calls = []
    agent = SupervisorAgent(FestivalAgent(lambda *args: calls.append(args)),
                            RouteAgent(lambda *args: calls.append(args)))
    result = run_user_handoff(agent, "귀가 길 알려줘", ConversationMemory(festival_id=FESTIVAL),
                              destination=destination)
    assert result.outcome == "clarification_needed"
    assert calls == []


def test_selected_festival_detail_and_search_go_to_festival():
    calls = []

    def call(name, args):
        calls.append((name, args))
        if name == "get_festival":
            return {"ok": True, "data": {"festival_id": FESTIVAL,
                                         "name": "축제", "source": "official", "last_synced_at": STAMP}}
        return {"ok": True, "data": {"items": [{"festival_id": FESTIVAL,
                                                 "name": "축제", "source": "official", "last_synced_at": STAMP}]}}

    agent = SupervisorAgent(FestivalAgent(call), RouteAgent(call))
    memory = ConversationMemory(festival_id=FESTIVAL)
    detail = run_user_handoff(agent, "이 축제 상세 정보 알려줘", memory)
    searched = run_user_handoff(agent, "서울 축제 찾아줘", memory, festival_query="서울빛초롱축제")
    assert detail.outcome == searched.outcome == "answered"
    assert calls == [("get_festival", {"festival_id": FESTIVAL}),
                     ("search_festivals", {"q": "서울빛초롱축제"})]


@pytest.mark.parametrize("message", [
    "날씨 알려줘", "귀가 길 혼잡도 알려줘", "동행 신고해줘", "예약해줘",
])
def test_unsupported_or_mixed_intent_never_calls_tools(message):
    calls = []
    agent = SupervisorAgent(FestivalAgent(lambda *args: calls.append(args)),
                            RouteAgent(lambda *args: calls.append(args)))
    result = run_user_handoff(agent, message, ConversationMemory(festival_id=FESTIVAL))
    assert result.outcome == "clarification_needed"
    assert calls == []


def test_prepared_handoff_never_extracts_id_or_destination_from_text():
    request = prepare_user_handoff("fst_654321 축제에서 서울역으로 귀가", ConversationMemory(festival_id=FESTIVAL))
    assert request.intent == "route"
    assert request.festival_id is None
    assert request.destination is None
