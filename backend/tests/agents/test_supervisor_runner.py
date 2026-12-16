"""Worker adapter dispatch with injected tools; no network or credentials."""

from unittest.mock import Mock

from agents.conversation_memory import ConversationMemory
from agents.roles.festival import FestivalAgent
from agents.roles.route import RouteAgent
from agents.roles.supervisor import SupervisorAgent, SupervisorResult
from agents.supervisor_runner import SupervisorWorkerRunner
from api.jobs.assistant_runner import AgentResult, RunInput
from api.schemas.assistant import AssistantRequest


def job(message):
    return RunInput("run_test", AssistantRequest(
        request_id="test-worker-adapter", message=message,
        context={"festival_id": "fst_123456"},
    ))


def test_route_uses_server_destination_and_returns_accepted_id(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    supervisor, festival, destination = Mock(), Mock(), Mock(return_value={"query": "서울역"})
    supervisor.run.return_value = SupervisorResult(
        "pending", "확인 중", ConversationMemory(festival_id="fst_123456"), "Route", "rr_123456")
    result = SupervisorWorkerRunner(supervisor, festival, destination_for=destination).run(job("귀가 길 알려줘"), Mock())
    assert result.route_request_id == "rr_123456"
    request, memory = supervisor.run.call_args.args
    assert request.destination["query"] == "서울역"
    assert memory.festival_id == "fst_123456"
    destination.assert_called_once()
    festival.run.assert_not_called()


def test_missing_destination_does_not_call_route_tool(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    tool = Mock(side_effect=AssertionError("route must not start"))
    supervisor = SupervisorAgent(FestivalAgent(tool), RouteAgent(tool))
    result = SupervisorWorkerRunner(supervisor, Mock()).run(job("귀가 길 알려줘"), Mock())
    assert "목적지" in result.answer and result.route_request_id is None
    tool.assert_not_called()


def test_ordinary_festival_question_preserves_existing_runner(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    supervisor, festival, destination = Mock(), Mock(), Mock()
    festival.run.return_value = AgentResult(answer="기존 날씨 안내")
    result = SupervisorWorkerRunner(supervisor, festival, destination_for=destination).run(job("날씨 알려줘"), Mock())
    assert result.answer == "기존 날씨 안내"
    supervisor.run.assert_not_called()
    destination.assert_not_called()


def test_emergency_preempts_every_runner_and_destination_lookup(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    supervisor, festival, destination = Mock(), Mock(), Mock()
    result = SupervisorWorkerRunner(supervisor, festival, destination_for=destination).run(
        job("지금 위협을 받고 있어"), Mock())
    assert "112" in result.answer
    supervisor.run.assert_not_called()
    festival.run.assert_not_called()
    destination.assert_not_called()


def test_safety_question_keeps_rag_lane(monkeypatch):
    from agents.rag import assistant_chat

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    knowledge = Mock(return_value=AgentResult(answer="승인된 동행 안전 안내"))
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    supervisor, festival = Mock(), Mock()
    result = SupervisorWorkerRunner(supervisor, festival).run(job("동행이 참가비를 입금하래"), Mock())
    assert result.answer == "승인된 동행 안전 안내"
    knowledge.assert_called_once()
    supervisor.run.assert_not_called()
    festival.run.assert_not_called()


def test_server_context_destination_model_is_read_without_callback(monkeypatch):
    from types import SimpleNamespace
    from api.schemas.routes import PlaceEndpoint

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    supervisor, festival = Mock(), Mock()
    supervisor.run.return_value = SupervisorResult(
        "pending", "확인 중", ConversationMemory(festival_id="fst_123456"), "Route", "rr_123456")
    request = SimpleNamespace(query=SimpleNamespace(
        message="귀가 길 알려줘", context=SimpleNamespace(
            festival_id="fst_123456", route_request_id=None,
            destination=PlaceEndpoint(query="서울역"))))
    result = SupervisorWorkerRunner(supervisor, festival).run(request, Mock())
    assert supervisor.run.call_args.args[0].destination["query"] == "서울역"
    assert "서울역" not in result.model_dump_json()
    assert result.route_request_id == "rr_123456"


def test_retry_with_existing_route_polls_instead_of_creating_route(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    tool = Mock(return_value={"ok": True, "data": {
        "route_request_id": "rr_123456", "route_status": "processing"}})
    supervisor = SupervisorAgent(FestivalAgent(tool), RouteAgent(tool))
    request = job("귀가 길 알려줘")
    request.query.context.route_request_id = "rr_123456"
    destination = Mock(side_effect=AssertionError("retry must not read destination"))
    result = SupervisorWorkerRunner(supervisor, Mock(), destination_for=destination).run(request, Mock())
    tool.assert_called_once_with("get_route_request_status", {"route_request_id": "rr_123456"})
    assert result.route_request_id == "rr_123456"
    destination.assert_not_called()


def test_existing_route_does_not_hijack_new_festival_question(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    supervisor, festival = Mock(), Mock()
    festival.run.return_value = AgentResult(answer="새 축제 검색 결과")
    request = job("다른 축제 찾아줘")
    request.query.context.route_request_id = "rr_123456"
    result = SupervisorWorkerRunner(supervisor, festival).run(request, Mock())
    assert result.answer == "새 축제 검색 결과"
    supervisor.run.assert_not_called()
    festival.run.assert_called_once()


def test_mixed_route_weather_question_does_not_fall_back_to_legacy(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    supervisor, festival = Mock(), Mock()
    result = SupervisorWorkerRunner(supervisor, festival).run(job("귀가 길과 날씨 알려줘"), Mock())
    assert "한 가지씩" in result.answer
    supervisor.run.assert_not_called()
    festival.run.assert_not_called()
