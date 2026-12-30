"""Regression coverage for snow-flower discovery with a selected festival."""

from unittest.mock import Mock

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
