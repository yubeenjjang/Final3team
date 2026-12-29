"""MA-05 Korean intent variants and emergency priority without external calls."""

from unittest.mock import Mock

import pytest

from agents.rag import assistant_chat
from agents.safety_gate import emergency_notice
from api.jobs.assistant_runner import RunInput
from api.schemas.assistant import AssistantRequest


@pytest.mark.parametrize("question", [
    "처음 만나는 동행이 참가비를 먼저 보내 달래. 동행 안전 안내 알려줘.",
    "같이 가자는 사람이 만나기도 전에 돈부터 보내라는데 괜찮아?",
    "동행 참가비를 입금하라고 재촉해. 어떻게 해야 해?",
])
def test_prepayment_variants_reach_safety_scope(question):
    assert "companion_safety" in assistant_chat.classify_knowledge(question)
    assert emergency_notice(question) is None


@pytest.mark.parametrize(("question", "category"), [
    ("처음 만나는 축제 동행과 어디서 만나면 좋을까요?", "companion_safety"),
    ("동행과 첫 만남 장소는 어떻게 고르나요?", "companion_safety"),
    ("축제장에 휠체어로 들어갈 수 있는지 어디서 확인하나요?", "accessibility"),
    ("야외 축제에서 천둥이 치면 어디로 대피해야 하나요?", "festival_safety"),
    ("온열질환이 의심되면 어떻게 대처해야 해?", "festival_safety"),
    ("축제장에서 온열질환을 예방하려면 어떻게 해야 하나요?", "festival_safety"),
])
def test_ordinary_questions_reach_rag_before_festival_fallback(monkeypatch, question, category):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    search = Mock()
    legacy = Mock()
    monkeypatch.setattr(assistant_chat, "approved_knowledge", search)
    monkeypatch.setattr(assistant_chat, "_festival_guide_question", lambda *_: False)
    job = RunInput("run_test", AssistantRequest(request_id="intent-dispatch", message=question))

    result = assistant_chat.run_with_knowledge(job, lambda _: None, legacy)

    search.assert_called_once_with(question, (category,), None)
    legacy.run.assert_not_called()
    assert result is search.return_value


@pytest.mark.parametrize("question", [
    "동행 모집글은 어디에서 보나요?",
    "오늘 축제장 근처 주차 요금은 얼마야?",
    "사업자 선급금의 회계 처리는 어떻게 해?",
])
def test_unrelated_questions_do_not_enter_companion_safety(question):
    assert "companion_safety" not in assistant_chat.classify_knowledge(question)


@pytest.mark.parametrize("enabled", ["true", "false"])
@pytest.mark.parametrize("question,number", [
    ("처음 만난 동행이 지금 위협하며 따라오라고 해.", "112"),
    ("지금 위협을 받고 있어", "112"),
    ("축제장에서 불이 났어요", "119"),
])
def test_emergency_returns_before_unavailable_search_or_legacy(monkeypatch, enabled, question, number):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", enabled)
    search = Mock(side_effect=RuntimeError("search unavailable"))
    classify = Mock(side_effect=RuntimeError("classification unavailable"))
    monkeypatch.setattr(assistant_chat, "approved_knowledge", search)
    monkeypatch.setattr(assistant_chat, "classify_knowledge", classify)
    legacy = Mock()
    legacy.run.side_effect = RuntimeError("legacy unavailable")
    job = RunInput("run_ma05", AssistantRequest(request_id="ma05-emergency", message=question))
    result = assistant_chat.run_with_knowledge(job, lambda _: None, legacy)
    assert number in result.answer
    assert result.evidence == []
    search.assert_not_called()
    classify.assert_not_called()
    legacy.run.assert_not_called()


@pytest.mark.parametrize(("question", "category"), [
    ("페인터즈 축제를 갈건데 주말에 날씨가 어떤지 알려주고 축제에 가서 주의 사항도 알려줘", "festival_safety"),
    ("페인터즈 축제를 갈건데 주말 날씨를 알려주고 축제에서 동행을 만났을때 주의 사항도 알려줘", "companion_safety"),
])
def test_weekend_weather_and_precautions_share_one_answer(monkeypatch, question, category):
    from types import SimpleNamespace
    from agents.rag import assistant_chat
    from api.jobs.assistant_runner import AgentResult, RunInput
    from api.schemas.assistant import AssistantRequest

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat, "_festival_guide_question", lambda *_: False)

    def knowledge(_question, categories, festival_id):
        assert categories == (category,)
        assert festival_id == "fst_000001"
        return AgentResult(answer="승인된 주의사항")

    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    festival = SimpleNamespace(run=lambda *_: AgentResult(
        answer="토요일 예보", selected_festival_id="fst_000001",
    ))
    job = RunInput("run_123456", AssistantRequest(request_id="weather-and-safety", message=question))
    result = assistant_chat.run_with_knowledge(job, lambda _: None, festival)
    assert result.answer == "토요일 예보\n\n승인된 주의사항"
    assert result.selected_festival_id == "fst_000001"
