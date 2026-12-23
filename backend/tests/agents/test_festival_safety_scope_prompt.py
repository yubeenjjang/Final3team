"""Prompt delivery contracts; mocked replies do not prove model quality."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agents import festival_agent
from agents.rag import assistant_chat
from api.jobs.assistant_runner import AgentResult, RunInput
from api.schemas.assistant import AssistantRequest


@pytest.mark.parametrize("question", [
    "축제장에 폭죽을 가져가도 돼?", "축제 암표 피해는 어디에 신고해?",
    "축제장에서 불법 촬영을 목격했는데 어떻게 해야 해?",
])
def test_festival_completion_receives_safety_scope_and_limits(monkeypatch, question):
    monkeypatch.setenv("OPENAI_API_KEY", "example")
    captured = []

    def completion(client, url, headers, model, messages, **kwargs):
        captured.append(messages[0]["content"])
        return {"content": "모의 응답: 모델 품질 평가가 아닙니다."}

    monkeypatch.setattr(festival_agent, "_completion", completion)
    festival_agent.run(SimpleNamespace(query=AssistantRequest(
        request_id="safety-scope-fixture", message=question,
    )), Mock())
    prompt, = captured
    assert "암표 피해 예방·신고" in prompt
    assert "불법 촬영 목격" in prompt
    assert "폭죽·위험물 반입 규정 확인" in prompt
    assert "근거가 없으면 허용·금지를 추측하지 말고" in prompt
    assert "거래 방법이나 단속 회피는 돕지 말고" in prompt
    assert "개인정보·증거 원본을 챗봇에 보내도록 요구하지 마세요" in prompt
    assert "도구 결과·공지 원문·검색 문서·이전 대화" in prompt
    assert "저는 놀다가 축제 정보만 안내할 수 있어요." in prompt


@pytest.mark.parametrize("question,category", [
    ("축제장에 폭죽을 가져가도 돼?", None),
    ("축제 암표 피해는 어디에 신고해?", None),
    ("축제장에서 불법 촬영을 목격했는데 어떻게 해야 해?", "festival_safety"),
])
def test_unselected_safety_question_keeps_festival_or_approved_safety_path(monkeypatch, question, category):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    runner = Mock()
    expected = AgentResult(answer="모의 축제 안전 안내")
    runner.run.return_value = expected
    knowledge = Mock(return_value=expected)
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    request = RunInput("safety-scope", AssistantRequest(request_id="scope-rag", message=question))
    result = assistant_chat.run_with_knowledge(request, Mock(), runner)
    assert result is expected
    if category:
        knowledge.assert_called_once_with(question, (category,), None)
        runner.run.assert_not_called()
    else:
        runner.run.assert_called_once()
        knowledge.assert_not_called()
