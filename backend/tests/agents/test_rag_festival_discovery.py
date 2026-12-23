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
