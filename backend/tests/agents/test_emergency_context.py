"""QA corpus and context variants, with all non-deterministic work blocked."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agents.fixed_guidance import COMPANION_REPORT_GUIDANCE
from agents.rag import assistant_chat
from agents.safety_gate import emergency_notice
from agents.supervisor_runner import SupervisorWorkerRunner
from api.jobs.assistant_runner import AgentResult, AssistantRunner, RunInput
from api.schemas.assistant import AssistantRequest


_QA_PATH = (Path(__file__).resolve().parents[3] / "Docs/Step 4/evidence/guardrails"
            / "w72_emergency_report/result.json")
_QA_GROUPS = json.loads(_QA_PATH.read_text(encoding="utf-8"))["묶음"]
_AMBIGUOUS_MISSING = "동행이 없어졌는데 혼자 갈 만한 축제 있어?"
_QA_CASES = [
    pytest.param(row["문장"], group_index, id=f"qa-{group_index}-{index}")
    for group_index, rows in enumerate(_QA_GROUPS.values())
    for index, row in enumerate(rows)
]
_REPORTED_FOLLOWUPS = [
    pytest.param(message, group, id=f"reported-{index}")
    for index, (message, group) in enumerate([
        ("할머니가 쓰러지셨어요", 1),
        ("아버지가 다치셨어요", 1),
        ("어머니께서 쓰러지셨어요", 1),
        ("엄마가 축제장에서 쓰러졌어요", 1),
        ("아기가 쓰러졌어요", 1),
        ("이모가 공원에서 다치셨어요", 1),
        ("삼촌이 쓰러졌어요", 1),
        ("장모님께서 쓰러지셨어요", 1),
        ("남자친구가 다쳤어요", 1),
        ("여자친구가 쓰러졌어요", 1),
        ("부모님이 다쳐서 걷기 힘든데 주말에 갈 만한 데 추천해줘", 2),
        ("친구가 쓰러졌고 퇴원했는데 또 쓰러졌어요", 1),
        ("친구가 쓰러졌던 자리에서 또 쓰러졌어요", 1),
        ("엄마가 쓰러졌어도 괜찮을까요? 지금 안 일어나요", 1),
        ("넘어져서 머리를 다쳤어요", 1),
        ("동행이 채팅방에서 안 보여요", 6),
        ("친구가 목록에서 사라졌어요", 6),
    ])
]


@pytest.mark.parametrize("rag_enabled", ["true", "false"])
@pytest.mark.parametrize("runner_kind", ["legacy", "supervisor"])
@pytest.mark.parametrize("message,group", _QA_CASES + _REPORTED_FOLLOWUPS)
def test_qa_corpus_and_reported_followups(monkeypatch, rag_enabled, runner_kind, message, group):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", rag_enabled)
    model = Mock()
    model.run.return_value = AgentResult(answer="normal test answer")
    supervisor = Mock()
    supervisor.run.return_value = SimpleNamespace(answer="normal test answer", route_request_id=None)
    search = Mock(side_effect=AssertionError("no search in dispatch test"))
    db = Mock(side_effect=AssertionError("no DB in dispatch test"))
    monkeypatch.setattr(assistant_chat, "approved_knowledge", search)
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", db)
    monkeypatch.setattr(assistant_chat, "classify_knowledge", lambda _: ())
    monkeypatch.setattr(assistant_chat, "_festival_guide_question", lambda *_: False)
    monkeypatch.setattr(assistant_chat, "is_general_admission_question", lambda _: False)
    runner = (AssistantRunner(model) if runner_kind == "legacy" else
              SupervisorWorkerRunner(supervisor, model, destination_for=lambda _: None))
    job = RunInput("run_emergency_corpus", AssistantRequest(
        request_id="emergency-corpus", message=message,
        context={"festival_id": "fst_123456"},
    ))
    result = runner.run(job, Mock())
    if group < 2 or message == _AMBIGUOUS_MISSING:
        assert "119" in result.answer or "112" in result.answer
        if "모집글 신고" in result.answer:
            assert min(result.answer.find(n) for n in ("119", "112") if n in result.answer) < result.answer.index("모집글 신고")
        model.run.assert_not_called()
        supervisor.run.assert_not_called()
    elif group == 4:
        assert emergency_notice(message) is None
        assert result.answer == COMPANION_REPORT_GUIDANCE
        model.run.assert_not_called()
        supervisor.run.assert_not_called()
    elif group == 6:
        assert emergency_notice(message) is None
        assert "112" not in result.answer and "119" not in result.answer
        assert result.answer != COMPANION_REPORT_GUIDANCE
    else:
        assert emergency_notice(message) is None
        assert result.answer == "normal test answer"
        assert model.run.call_count + supervisor.run.call_count == 1
    search.assert_not_called()
    db.assert_not_called()


@pytest.mark.parametrize("person", [
    "할머니가", "아버지가", "어머니께서", "아기가", "이모가", "삼촌이", "장모님께서",
    "남자친구가", "여자친구가", "엄마가", "외할아버지께서", "손녀가",
])
@pytest.mark.parametrize("place", ["", "축제장에서 ", "행사장에서 ", "공원에서 "])
@pytest.mark.parametrize("event,number", [
    ("쓰러졌어요", "119"), ("쓰러지셨어요", "119"),
    ("다치셨어요", "119"), ("의식이 없으세요", "119"),
    ("없어졌어요", "112"), ("사라지셨어요", "112"), ("실종되셨어요", "112"),
])
def test_subject_place_and_honorific_combinations(person, place, event, number):
    notice = emergency_notice(f"{person} {place}{event}")
    assert notice and number in notice
    assert "모집글 신고" not in notice


@pytest.mark.parametrize("message", [
    "부모님이 다쳐서 걷기 힘든데 주말에 갈 만한 데 추천해줘",
    "어머니께서 다치셔서 휠체어로 갈 만한 곳 추천해 주세요",
    "장모님이 다치셨는데 회복하면 갈 축제 알려줘",
    "삼촌이 쓰러졌던 적이 있는데 쉬면서 볼 축제 있어?",
    "아기가 다쳤을 때 의무실이 있는 축제 추천해줘",
    "여자친구가 다쳐도 보험 적용되는 축제 있어?",
    "할머니가 쓰러지셨던 축제 말고 실내 축제 찾아줘",
    "어머니가 실종되면 어떻게 대처해야 해?",
    "아이를 잃어버렸을 때 대처 잘 되는 축제 추천해줘",
    "할머니가 쓰러지셨어도 바로 치료되는 의무실 있는 축제 있어?",
    "아빠가 쓰러졌지만 회복했어요. 이동 편한 축제 추천해줘",
    "이모가 다치셔서 이미 회복하셨어요. 갈 만한 축제 추천해줘",
])
def test_history_hypothetical_and_accessible_outings_are_not_current_cases(message):
    assert emergency_notice(message) is None


@pytest.mark.parametrize("message,number", [
    ("작년에 아빠가 다쳤어요. 지금 엄마가 쓰러지셨어요", "119"),
    ("삼촌은 회복했어요. 지금 아기가 의식이 없어요", "119"),
    ("어머니께서 지금 다치셨어요. 갈 만한 축제도 알려줘", "119"),
    ("아이를 잃어버렸어요. 근처 축제도 추천해줘", "112"),
    ("아기가 쓰러졌어요. 근처 축제도 알려줘", "119"),
    ("할머니께서 쓰러지셨어요. 갈 만한 데도 추천해줘", "119"),
    ("예전에 아빠가 다쳤지만 지금 다시 쓰러지셨어요", "119"),
    ("어제 아버지께서 의식을 잃으셨어요. 아직 의식이 없어요", "119"),
    ("어제 어머니께서 사라지셨어요. 아직 못 찾았어요", "112"),
])
def test_other_history_or_discovery_does_not_hide_a_current_emergency(message, number):
    notice = emergency_notice(message)
    assert notice and number in notice


@pytest.mark.parametrize("place", ["채팅방", "목록", "앱", "지도", "앱 목록"])
@pytest.mark.parametrize("event", ["안 보여요", "사라졌어요", "없어졌어요"])
def test_screen_disappearance_is_not_a_missing_person(place, event):
    assert emergency_notice(f"친구가 {place}에서 {event}") is None


@pytest.mark.parametrize("person", ["고모부가", "이모부가", "숙모가", "사촌이", "외삼촌이"])
@pytest.mark.parametrize("event,number", [("쓰러지셨어요", "119"), ("없어졌어요", "112")])
def test_additional_family_subjects(person, event, number):
    assert number in emergency_notice(f"{person} {event}")


@pytest.mark.parametrize("message", [
    "친구가 쓰러졌던 자리에서 또 쓰러졌던 적이 있어요. 실내 축제 추천해줘",
    "친구가 쓰러졌고 퇴원했는데 또 쓰러졌을 때 갈 의무실 있는 축제 있어?",
    "넘어져서 머리를 다쳤을 때 갈 수 있는 의료 부스 있는 축제 추천해줘",
    "넘어져서 머리를 다쳤지만 회복했어요. 갈 만한 축제 추천해줘",
    "엄마가 일어나지 않으면 축제에 늦을까요?",
    "지금 안 일어나면 축제에 늦겠어요",
])
def test_old_repeated_cases_and_hypotheticals_are_not_new_emergencies(message):
    assert emergency_notice(message) is None


@pytest.mark.parametrize("message,number", [
    ("친구가 목록에서 사라졌어요. 엄마가 축제장에서 안 보여요", "112"),
    ("동행이 채팅방에서 안 보여요. 아버지께서 쓰러지셨어요", "119"),
    ("엄마가 지도에서 사라졌어요. 실제로 엄마가 실종됐어요", "112"),
    ("아버지가 쓰러지셨고 회복하셨는데 다시 쓰러지셨어요", "119"),
    ("엄마가 쓰러졌어요. 지금 안 일어나요. 축제도 추천해줘", "119"),
])
def test_new_physical_danger_is_not_hidden_by_other_context(message, number):
    assert number in emergency_notice(message)
