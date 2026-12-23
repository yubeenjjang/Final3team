"""Discovery must not reuse a selected occurrence's venue; no live calls."""

from unittest.mock import Mock, MagicMock

import pytest

from agents.rag import assistant_chat
from api.jobs.assistant_runner import AgentResult, RunInput, UsedTool
from api.schemas.assistant import AssistantRequest


def job(question, selected="fst_000002"):
    return RunInput("run_discovery", AssistantRequest(
        request_id="discovery-fixture", message=question, reference_date="2026-12-23",
        context={"festival_id": selected},
    ))


@pytest.mark.parametrize("selected", [None, "fst_000002"])
@pytest.mark.parametrize("question", [
    "1월에 눈꽃 보러 가고 싶은데 어디서 해?",
    "2027년 1월에 눈꽃 보러 가고 싶은데 어디서 해?",
    "이번 주말 서울에서 갈 만한 축제 추천해줘",
    "다음 주 부산에서 볼 만한 축제 있어?",
    "다른 축제 찾아줘",
    "무료 축제 추천해줘",
    "벚꽃 보러 가고 싶은데 어디로 가면 돼?",
    "이번 주말에 열리는 축제 목록 알려줘",
])
def test_discovery_reaches_festival_runner_without_occurrence_lookup(monkeypatch, selected, question):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    database = Mock(side_effect=AssertionError("discovery must not look up the old occurrence"))
    occurrence = Mock(side_effect=AssertionError("discovery must not answer the old venue"))
    knowledge = Mock(side_effect=AssertionError("discovery is not common guide retrieval"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", database)
    monkeypatch.setattr(assistant_chat, "occurrence_answer", occurrence)
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    festival = Mock()
    expected = AgentResult(answer="새 축제 검색 결과", used_tools=[UsedTool(tool="search_festivals", ok=True)])
    festival.run.return_value = expected
    request = job(question, selected)
    step = Mock()

    result = assistant_chat.run_with_knowledge(request, step, festival)

    assert result is expected
    festival.run.assert_called_once_with(request, step)
    assert request.query.context.festival_id == selected
    assert result.selected_festival_id is None
    database.assert_not_called()
    occurrence.assert_not_called()
    knowledge.assert_not_called()


@pytest.mark.parametrize("question", [
    "이 축제는 어디서 해?",
    "2027 광화문 마켓은 어디서 해?",
    "이 축제 입장료는 얼마야?",
    "이 축제는 반려견을 데려갈 수 있어?",
    "이 축제는 올해 몇 회야?",
    "무료 축제인지 확인하는 방법 알려줘",
])
def test_existing_occurrence_and_general_guide_questions_keep_their_path(monkeypatch, question):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    expected = AgentResult(answer="검증한 회차 안내")
    occurrence = Mock(return_value=expected)
    monkeypatch.setattr(assistant_chat, "occurrence_answer", occurrence)
    festival = Mock()

    assert assistant_chat.run_with_knowledge(job(question), Mock(), festival) is expected
    occurrence.assert_called_once()
    festival.run.assert_not_called()


def test_discovery_plus_safety_combines_search_and_common_guidance(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    occurrence = Mock(side_effect=AssertionError("no old occurrence"))
    monkeypatch.setattr(assistant_chat, "occurrence_answer", occurrence)
    knowledge = Mock(return_value=AgentResult(answer="공통 안전 안내"))
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    festival = Mock()
    festival.run.return_value = AgentResult(answer="새 축제 검색 결과")
    result = assistant_chat.run_with_knowledge(job("축제 추천해줘. 인파 안전수칙도 알려줘."), Mock(), festival)
    assert "새 축제 검색 결과" in result.answer and "공통 안전 안내" in result.answer
    festival.run.assert_called_once()
    assert knowledge.call_args.args[1] == ("festival_safety",)
    occurrence.assert_not_called()


def test_app_guide_is_not_mistaken_for_discovery(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    expected = AgentResult(answer="검수한 관심 축제 저장 안내")
    knowledge = Mock(return_value=expected)
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    festival = Mock()
    assert assistant_chat.run_with_knowledge(job("놀다가 관심 축제 저장하는 방법 알려줘"), Mock(), festival) is expected
    assert knowledge.call_args.args[1] == ("app_guide",)
    festival.run.assert_not_called()


def test_emergency_still_precedes_discovery(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    festival = Mock()
    result = assistant_chat.run_with_knowledge(job("지금 위협을 받고 있어요. 1월 축제 추천해줘"), Mock(), festival)
    assert "112" in result.answer
    assert result.used_tools == []
    festival.run.assert_not_called()
