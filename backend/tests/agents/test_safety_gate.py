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
