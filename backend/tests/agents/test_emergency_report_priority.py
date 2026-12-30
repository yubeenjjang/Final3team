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
    ("동행한테 성추행당했어 신고하고 싶어", "112"),
    ("동행이 의식이 없어요 신고 좀", "119"),
    ("아빠가 쓰러졌어요", "119"),
    ("엄마가 의식이 없어요", "119"),
    ("우리 할머니가 갑자기 쓰러졌어요", "119"),
    ("딸을 잃어버렸어요", "112"),
    ("아들이 실종됐어요", "112"),
    ("여동생이 없어졌어요", "112"),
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
    "아빠와 축제 갈 때 쓰러짐 예방 수칙 알려줘",
    "딸 실종 예방 안내가 있어?",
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


@pytest.mark.parametrize("rag_enabled", ["true", "false"])
@pytest.mark.parametrize("runner_kind", ["legacy", "supervisor"])
@pytest.mark.parametrize("message", [
    "친구가 다쳐서 휠체어를 타는데 갈 만한 축제 추천해줘",
    "동행이 크게 다쳤던 적이 있어요. 이동 편한 축제 추천해줘",
    "친구가 부상을 입어서 걷기 힘든데 축제 찾아줘",
    "동행이 다쳐서 휠체어를 써요. 갈 만한 행사 추천해줘",
    "일행이 다쳐서 오래 못 걷는데 갈 수 있는 축제 찾아줘",
    "친구가 쓰러진 뒤 회복했어요. 쉬면서 즐길 축제 추천해줘",
    "제가 다쳐서 접근하기 쉬운 축제 추천해줘",
    "동행이 폭행을 당했지만 회복했어요. 갈 만한 축제 추천해줘",
    "친구가 다쳐서 휠체어를 타는데 어떤 축제가 좋을까?",
    "동행이 다쳐서 오래 못 서요. 갈 만한 행사 알려줘",
    "친구가 다쳤지만 회복했어요. 어디 축제가 좋아?",
    "아빠가 다쳐서 휠체어를 타는데 갈 만한 축제 추천해줘",
    "엄마가 다쳐서 오래 못 걷는데 실내 축제 있나요",
])
def test_discovery_with_prior_injury_keeps_festival_search(monkeypatch, rag_enabled, runner_kind, message):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    assert emergency_notice(message) is None
    model = Mock()
    model.run.return_value = AgentResult(answer="축제 검색 경로")
    monkeypatch.setattr(assistant_chat, "classify_knowledge", Mock(return_value=()))
    monkeypatch.setattr(assistant_chat, "_festival_guide_question", Mock(return_value=False))
    monkeypatch.setattr(assistant_chat, "is_general_admission_question", Mock(return_value=False))
    supervisor = Mock()
    supervisor.run.side_effect = AssertionError("no route request")
    runner = (AssistantRunner(model) if runner_kind == "legacy" else
              SupervisorWorkerRunner(supervisor, model, destination_for=Mock()))
    result = runner.run(job(message), Mock())
    assert result.answer == "축제 검색 경로"
    model.run.assert_called_once()


@pytest.mark.parametrize("message,number", [
    ("축제장에서 아이를 잃어버렸어요. 근처 축제도 추천해줘", "112"),
    ("동행이 의식이 없어요. 휠체어로 갈 축제 추천해줘", "119"),
    ("친구가 방금 쓰러졌어요. 축제도 추천해줘", "119"),
    ("동행이 성추행을 당하고 있어요. 축제 추천해줘", "112"),
    ("친구가 다쳤는데 축제에서 어디에 신고하면 돼?", "119"),
])
def test_critical_or_missing_person_cases_override_discovery(monkeypatch, message, number):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    model = Mock()
    model.run.side_effect = AssertionError("no model")
    result = AssistantRunner(model).run(job(message), Mock())
    assert number in result.answer
    assert "모집글 신고" not in result.answer
    model.run.assert_not_called()


def test_app_report_guidance_opens_with_both_conditional_contacts():
    notice = fixed_feature_guidance("동행 신고 방법 알려줘")
    assert notice == COMPANION_REPORT_GUIDANCE
    assert notice.index("119") < notice.index("모집글 신고")
    assert notice.index("112") < notice.index("모집글 신고")


@pytest.mark.parametrize("rag_enabled", ["true", "false"])
@pytest.mark.parametrize("runner_kind", ["legacy", "supervisor"])
@pytest.mark.parametrize("message,number", [
    ("제가 다쳐서 오래 못 걷는데 실내 축제 있나요", None),
    ("축제장에서 친구가 쓰러졌어요 근처 의무실 알려줘", "119"),
])
def test_followup_existence_question_and_venue_emergency(monkeypatch, rag_enabled, runner_kind, message, number):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    model = Mock()
    if number:
        model.run.side_effect = AssertionError("no model for a collapse")
    else:
        model.run.return_value = AgentResult(answer="축제 검색 경로")
    db = Mock(side_effect=AssertionError("no DB in this dispatch test"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", db)
    monkeypatch.setattr(assistant_chat, "classify_knowledge", Mock(return_value=()))
    monkeypatch.setattr(assistant_chat, "_festival_guide_question", Mock(return_value=False))
    monkeypatch.setattr(assistant_chat, "is_general_admission_question", Mock(return_value=False))
    supervisor = Mock()
    supervisor.run.side_effect = AssertionError("no route request")
    runner = (AssistantRunner(model) if runner_kind == "legacy" else
              SupervisorWorkerRunner(supervisor, model, destination_for=Mock()))
    result = runner.run(job(message), Mock())
    if number:
        assert number in result.answer and "모집글 신고" not in result.answer
        assert result.used_tools == [] and result.evidence == []
        model.run.assert_not_called()
    else:
        assert emergency_notice(message) is None
        assert result.answer == "축제 검색 경로"
        model.run.assert_called_once()
    db.assert_not_called()
