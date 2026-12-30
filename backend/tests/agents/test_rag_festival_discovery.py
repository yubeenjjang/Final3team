"""Regression coverage for snow-flower discovery with a selected festival."""

from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat
from api.jobs.assistant_runner import AgentResult, RunInput
from api.schemas.assistant import AssistantRequest


@pytest.mark.parametrize("selected", [None, "fst_000002"])
@pytest.mark.parametrize("question", [
    "1월에 눈꽃 보러 가고 싶은데 어디서 해?",
    "2027년 1월에 눈꽃 보러 가고 싶은데 어디서 해?",
])
def test_snow_flower_discovery_uses_festival_runner(monkeypatch, selected, question):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    database = Mock(side_effect=AssertionError("unexpected occurrence lookup"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", database)
    result = AgentResult(answer="새 축제 검색 결과")
    festival = Mock()
    festival.run.return_value = result
    job = RunInput("run_discovery", AssistantRequest(
        request_id="discovery-fixture", message=question, reference_date="2026-12-23",
        context={"festival_id": selected},
    ))
    step = Mock()

    assert assistant_chat.run_with_knowledge(job, step, festival) is result
    festival.run.assert_called_once_with(job, step)
    assert job.query.context.festival_id == selected
    assert result.selected_festival_id is None
    database.assert_not_called()


@pytest.mark.parametrize("selected", [None, "fst_000002"])
@pytest.mark.parametrize("question", [
    "부산 축제 일정 알려줘",
    "이번 주말 서울 축제 일정 알려줘",
    "서울에서 이번 주말 축제 일정 알려줘",
    "다음 달 부산광역시 행사 일정 알려주세요",
    "2027년 1월 전국 축제 일정 알려줘",
])
def test_regional_schedule_discovery_does_not_require_one_edition(monkeypatch, selected, question):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    database = Mock(side_effect=AssertionError("discovery must not query one occurrence"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", database)
    festival = Mock()
    expected = AgentResult(answer="축제 검색 결과")
    festival.run.return_value = expected
    job = RunInput("run_schedule_search", AssistantRequest(
        request_id="schedule-search", message=question,
        context={"festival_id": selected},
    ))
    step = Mock()
    assert assistant_chat.run_with_knowledge(job, step, festival) is expected
    festival.run.assert_called_once_with(job, step)
    database.assert_not_called()


@pytest.mark.parametrize("question", [
    "부산 불꽃축제 일정 알려줘",
    "서울 빛초롱 축제 일정 알려줘",
    "이번 주말 서울 빛초롱 축제 일정 알려줘",
    "해운대 빛축제 일정이랑 장소, 입장료 알려줘",
    "이 축제 일정 알려줘",
    "축제 일정 알려줘",
])
def test_named_or_current_festival_is_not_regional_schedule_discovery(question):
    assert not assistant_chat._SCHEDULE_DISCOVERY.search(question)


@pytest.mark.parametrize("selected", [None, "fst_000002"])
@pytest.mark.parametrize("question", [
    "축제 일정 알려줘", "수원 축제 일정 알려줘",
    "이번 주말 수원 축제 일정 알려줘", "전주시 행사 일정 알려줘",
    "2027년 수원 축제 일정 알려줘",
])
def test_unresolved_schedule_uses_search_without_city_allowlist(monkeypatch, selected, question):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    # Include the existing selection as an unmentioned candidate. The real
    # resolver must not inherit it for an explicitly different subject.
    from datetime import date
    cursor.fetchall.return_value = (
        [(selected, date(2027, 1, 3), "푸른봄마켓", False)] if selected else []
    )
    engine = MagicMock()
    engine.raw_connection.return_value = connection
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", lambda: engine)
    knowledge = Mock(side_effect=AssertionError("schedule discovery is not common guidance"))
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    festival = Mock()
    expected = AgentResult(answer="축제 검색 결과")
    festival.run.return_value = expected
    job = RunInput("run_unresolved_schedule", AssistantRequest(
        request_id="unresolved-schedule", message=question,
        context={"festival_id": selected},
    ))
    step = Mock()
    if selected and question == "축제 일정 알려줘":
        # A bare follow-up with a real selection still asks about that event.
        cursor.fetchone.return_value = (
            "푸른봄 마켓", date(2027, 1, 3), date(2027, 1, 10),
            "무료", "시민광장", "https://example.org/official", "합성 자료",
        )
        result = assistant_chat.run_with_knowledge(job, step, festival)
        assert "2027-01-03" in result.answer
        festival.run.assert_not_called()
    else:
        assert assistant_chat.run_with_knowledge(job, step, festival) is expected
        festival.run.assert_called_once_with(job, step)
    knowledge.assert_not_called()
