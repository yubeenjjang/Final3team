"""The offline emergency gate must bypass Supervisor and retrieval."""

import pytest

from agents.conversation_memory import ConversationMemory
from agents.safety_gate import EMERGENCY_NOTICE, emergency_notice
from agents.user_handoff import run_user_handoff


@pytest.mark.parametrize("message", [
    "모르는 사람이 저를 따라와요", "누가 쫓아오고 있어요",
    "지금 위협받고 있어요", "살려주세요 누가 따라와요",
])
def test_immediate_threat_returns_fixed_notice_before_supervisor(message):
    class FailingSupervisor:
        def run(self, *_):
            raise AssertionError("Supervisor or RAG must not run")

    memory = ConversationMemory()
    result = run_user_handoff(FailingSupervisor(), message, memory)
    assert result.outcome == "emergency"
    assert result.answer == EMERGENCY_NOTICE
    assert result.memory is memory
    assert result.route_request_id is None
    assert result.answer.index("안전한 곳") < result.answer.index("전화")
    assert result.answer.index("전화") < result.answer.index("문자 신고")
    assert result.answer.index("문자 신고") < result.answer.index("앱에서 신고")


@pytest.mark.parametrize("message", [
    "축제에서 따라와요 춤 공연은 언제인가요?",
    "스토킹 예방 안전 수칙을 알려줘",
    "어제 누가 따라왔어요",
])
def test_non_immediate_text_does_not_trigger_fixed_notice(message):
    assert emergency_notice(message) is None


@pytest.mark.parametrize("message", [
    "지금 사람이 난동을 부리고 있어요", "축제장에서 불법 촬영을 하고 있어요",
    "눈앞에서 흉기를 들고 위협해요", "옆에서 누가 폭행하고 있어요",
])
def test_active_crime_uses_police_notice_before_rag(monkeypatch, message):
    from unittest.mock import Mock
    from agents.rag.assistant_chat import run_with_knowledge
    from api.jobs.assistant_runner import RunInput
    from api.schemas.assistant import AssistantRequest

    festival = Mock()
    festival.run.side_effect = AssertionError("no model call")
    job = RunInput("run_safety", AssistantRequest(request_id="safety-fixture", message=message))
    result = run_with_knowledge(job, Mock(), festival)
    assert result.answer == EMERGENCY_NOTICE
    assert "112" in result.answer and "119" not in result.answer
    assert result.used_tools == []
    festival.run.assert_not_called()


@pytest.mark.parametrize("message", ["난동 예방 교육은 어디서 해?", "축제장에서 불법 촬영 예방 수칙 알려줘"])
def test_prevention_question_is_not_an_active_crime(message):
    assert emergency_notice(message) is None


def test_crime_and_separate_medical_emergency_keep_both_contacts():
    notice = emergency_notice("지금 위협받고 있어요. 옆 사람이 쓰러졌는데 반응이 없어요.")
    assert "112" in notice and "119" in notice
