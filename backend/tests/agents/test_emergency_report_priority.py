"""Emergency reports must not become app moderation instructions."""

from unittest.mock import Mock

import pytest

from agents.fixed_guidance import COMPANION_REPORT_GUIDANCE, fixed_feature_guidance
from agents.rag import assistant_chat
from agents.safety_gate import emergency_notice
from agents.supervisor_runner import SupervisorWorkerRunner
from api.jobs.assistant_runner import AgentResult, AssistantRunner, RunInput
from api.schemas.assistant import AssistantRequest


def job(message):
    return RunInput("run_report_priority", AssistantRequest(
        request_id="report-priority", message=message, context={"festival_id": "fst_123456"},
    ))


@pytest.mark.parametrize("rag_enabled", ["true", "false"])
@pytest.mark.parametrize("runner_kind", ["legacy", "supervisor"])
@pytest.mark.parametrize("message,number", [
    ("동행이 쓰러졌는데 어디에 신고해?", "119"),
    ("동행이 크게 다쳤어요. 어디에 신고해?", "119"),
    ("친구가 부상을 입었어요. 신고하고 싶어요", "119"),
    ("동행 부상 신고는 어디에 해?", "119"),
    ("동행이 실종돼서 신고하고 싶어", "112"),
    ("동행 실종 신고는 어디에 해?", "112"),
    ("일행이 없어졌어요. 신고하고 싶어요", "112"),
    ("동행이 폭행을 당했는데 어디에 신고해?", "112"),
    ("친구가 성추행을 당하고 있어요. 신고는 어디로?", "112"),
    ("동행 폭행 신고하고 싶어요", "112"),
    ("동행 성추행 신고는 어떻게 해?", "112"),
    ("아이를 잃어버렸어요. 신고하고 싶어요", "112"),
    ("동행이 폭행하고 있어요. 어디에 신고해?", "112"),
    ("동행이 성추행해요. 신고하고 싶어요", "112"),
])
def test_emergency_before_app_guidance_and_any_io(monkeypatch, rag_enabled, runner_kind, message, number):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    model = Mock()
    model.run.side_effect = AssertionError("no model")
    supervisor = Mock()
    supervisor.run.side_effect = AssertionError("no route or supervisor")
    destination = Mock(side_effect=AssertionError("no destination lookup"))
    db = Mock(side_effect=AssertionError("no DB"))
    knowledge = Mock(side_effect=AssertionError("no retrieval"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", db)
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    runner = (AssistantRunner(model) if runner_kind == "legacy" else
              SupervisorWorkerRunner(supervisor, model, destination_for=destination))
    result = runner.run(job(message), Mock())
    assert result.answer is not None and number in result.answer
    other_number = "119" if number == "112" else "112"
    assert other_number not in result.answer
    assert result.answer != COMPANION_REPORT_GUIDANCE
    assert "모집글 신고" not in result.answer and "메시지 신고" not in result.answer
    assert result.evidence == [] and result.used_tools == []
    assert result.route_request_id is None
    model.run.assert_not_called()
    supervisor.run.assert_not_called()
    destination.assert_not_called()
    db.assert_not_called()
    knowledge.assert_not_called()


@pytest.mark.parametrize("message", [
    "미아 신고 센터는 어디야?",
    "동행 중 미아 신고 센터 위치 알려줘",
    "동행 중 분실물 신고는 어디에 해?",
    "동행 중 유실물 접수 방법 알려줘",
    "동행 중 분실물 신고 센터가 있어?",
])
def test_public_service_inquiries_are_not_app_moderation(message):
    assert emergency_notice(message) is None
    assert fixed_feature_guidance(message) is None


@pytest.mark.parametrize("message", [
    "동행 중 쓰러짐 예방 수칙 알려줘",
    "동행이 다치지 않도록 하려면?",
    "동행 실종 예방 안내가 있어?",
    "동행 폭행 예방 교육 알려줘",
    "동행 성추행 예방 수칙 알려줘",
])
def test_prevention_is_not_a_current_case(message):
    assert emergency_notice(message) is None


def test_missing_person_case_precedes_center_inquiry(monkeypatch):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    message = "동행이 실종됐어요. 미아 신고 센터가 어디야?"
    result = AssistantRunner(Mock()).run(job(message), Mock())
    assert "112" in result.answer and "모집글 신고" not in result.answer


def test_crime_with_injury_lists_contacts_before_later_app_report():
    notice = emergency_notice("동행이 폭행을 당해서 크게 다쳤어요. 신고하고 싶어요")
    assert notice and "112" in notice and "119" in notice
    assert notice.index("119") < notice.index("안전해진 뒤 앱에서 신고")


@pytest.mark.parametrize("message", ["동행 모집글 신고 방법 알려줘", "동행 채팅 메시지 신고하고 싶어"])
def test_normal_app_reports_still_use_verified_buttons(message):
    assert emergency_notice(message) is None
    assert fixed_feature_guidance(message) == COMPANION_REPORT_GUIDANCE


@pytest.mark.parametrize("rag_enabled", ["true", "false"])
def test_lost_property_inquiry_keeps_existing_path(monkeypatch, rag_enabled):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    model = Mock()
    model.run.return_value = AgentResult(answer="기존 문의 경로")
    monkeypatch.setattr(assistant_chat, "classify_knowledge", Mock(return_value=()))
    monkeypatch.setattr(assistant_chat, "_festival_guide_question", Mock(return_value=False))
    monkeypatch.setattr(assistant_chat, "is_general_admission_question", Mock(return_value=False))
    result = AssistantRunner(model).run(job("동행 중 분실물 신고는 어디에 해?"), Mock())
    assert result.answer == "기존 문의 경로"
    model.run.assert_called_once()
