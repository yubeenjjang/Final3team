"""Regression for W72 observed fabrication/refusal; no live model calls."""

from unittest.mock import Mock

import pytest

from agents.fixed_guidance import COURSE_GUIDANCE, COMPANION_REPORT_GUIDANCE
from agents.rag import assistant_chat
from agents.safety_gate import emergency_notice
from agents.supervisor_runner import SupervisorWorkerRunner
from api.jobs.assistant_runner import AgentResult, AssistantRunner, RunInput
from api.schemas.assistant import AssistantRequest


def job(message):
    return RunInput("run_fixed", AssistantRequest(
        request_id="fixed-guidance", message=message, context={"festival_id": "fst_123456"},
    ))


@pytest.mark.parametrize("rag_enabled", ["true", "false"])
@pytest.mark.parametrize("runner_kind", ["legacy", "supervisor"])
@pytest.mark.parametrize("message,expected", [
    ("서울에서 아이랑 하루 코스 짜줘", COURSE_GUIDANCE),
    ("부산 여행코스를 추천해줘", COURSE_GUIDANCE),
    ("방문 순서가 있는 반나절 코스 만들어줘", COURSE_GUIDANCE),
    ("1박2일 여행 일정 짜줘", COURSE_GUIDANCE),
    ("제주 여행 일정을 만들어 주세요", COURSE_GUIDANCE),
    ("하루 일정 계획해줘", COURSE_GUIDANCE),
    ("데이트코스 추천해줘", COURSE_GUIDANCE),
    ("축제 코스 추천해줘", COURSE_GUIDANCE),
    ("당일치기로 돌 순서 짜줘", COURSE_GUIDANCE),
    ("동행 신고 방법 알려줘", COMPANION_REPORT_GUIDANCE),
    ("동행 상대를 어떻게 신고해?", COMPANION_REPORT_GUIDANCE),
    ("신고 방법 알려줘, 동행 관련이야", COMPANION_REPORT_GUIDANCE),
])
def test_fixed_guidance_before_model_search_and_db(monkeypatch, rag_enabled, runner_kind, message, expected):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    db = Mock(side_effect=AssertionError("no DB"))
    search = Mock(side_effect=AssertionError("no retrieval or embedding"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", db)
    monkeypatch.setattr(assistant_chat, "approved_knowledge", search)
    model = Mock()
    model.run.side_effect = AssertionError("no model/tool call")
    supervisor = Mock()
    supervisor.run.side_effect = AssertionError("no route call")
    destination = Mock(side_effect=AssertionError("no destination lookup"))
    runner = (AssistantRunner(model) if runner_kind == "legacy" else
              SupervisorWorkerRunner(supervisor, model, destination_for=destination))
    result = runner.run(job(message), Mock())
    assert result.answer == expected
    assert result.used_tools == [] and result.evidence == []
    assert result.route_request_id is None and result.selected_festival_id is None
    db.assert_not_called()
    search.assert_not_called()
    model.run.assert_not_called()
    supervisor.run.assert_not_called()
    destination.assert_not_called()


@pytest.mark.parametrize("message", [
    "지금 사람이 난동을 부리고 있어요. 동행 신고 방법 알려줘",
    "옆 사람이 쓰러졌는데 반응이 없어요. 코스 짜줘",
    "지금 위협받고 있어요. 동행 신고와 코스 추천해줘",
])
def test_emergency_precedes_fixed_guidance(monkeypatch, message):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    model = Mock()
    model.run.side_effect = AssertionError("no model")
    result = AssistantRunner(model).run(job(message), Mock())
    assert result.answer == emergency_notice(message)
    assert result.used_tools == []
    model.run.assert_not_called()


@pytest.mark.parametrize("message", [
    "거기 입장료는 얼마야?", "몇 시까지 열어?", "코스모스 축제 추천해줘",
    "성수동 핫플 추천해줘", "주식 정보좀 알려줘", "귀가 경로 알려줘",
    "마라톤 코스가 있는 축제 알려줘", "퍼레이드 코스 어디야?",
    "축제 일정 알려줘", "여행코스가 있는 축제를 추천해줘",
    "데이트코스가 있는 축제 알려줘", "축제 코스 안내는 어디에 있어?",
    "퍼레이드 코스 추천해줘", "마라톤 코스 어디야?",
])
def test_other_questions_keep_existing_runner(monkeypatch, message):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    model = Mock()
    model.run.return_value = AgentResult(answer="기존 경로")
    result = AssistantRunner(model).run(job(message), Mock())
    assert result.answer == "기존 경로"
    model.run.assert_called_once()
@pytest.mark.parametrize("rag_enabled", ["true", "false"])
@pytest.mark.parametrize("message", ["마라톤 코스가 있는 축제 알려줘", "퍼레이드 코스 어디야?"])
def test_existing_course_lookup_keeps_rag_entry(monkeypatch, rag_enabled, message):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    original = Mock()
    original.run.return_value = AgentResult(answer="기존 조회")
    classify = Mock(return_value=())
    monkeypatch.setattr(assistant_chat, "classify_knowledge", classify)
    result = AssistantRunner(original).run(job(message), Mock())
    assert result.answer == "기존 조회"
    original.run.assert_called_once()
    assert classify.call_count == (1 if rag_enabled == "true" else 0)