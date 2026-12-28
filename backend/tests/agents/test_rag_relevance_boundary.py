"""Offline regressions for public-only relevance inputs and topic mismatch."""

import io
import json
from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat
from agents.rag.relevance import select_relevant_candidate
from api.jobs.assistant_runner import AgentResult, RunInput
from api.schemas.assistant import AssistantRequest


def response(selection):
    return io.BytesIO(json.dumps({"status": "completed", "output": [{
        "type": "message", "content": [{"type": "output_text", "text": json.dumps(selection)}],
    }]}).encode())


def verified_model(selection):
    def model(req, **kwargs):
        payload = json.loads(req.data)
        if payload["text"]["format"]["name"] == "passage_support":
            passages = json.loads(payload["input"][1]["content"])["passages"]
            return response({category: {"answerable": True, "support_quote": rows[0]["content"],
                                        "coverage": "direct", "missing_information": []}
                             for category, rows in passages.items()})
        return response(selection)
    return model


@pytest.mark.parametrize("question,content", [
    ("놀이기구 탈 때 주의사항은?", "번개가 치면 실내로 대피하세요."),
    ("회전목마 안전수칙은?", "인파가 밀집하면 이동을 멈추세요."),
    ("밤길 안전하게 다니려면?", "인파가 밀집하면 이동을 멈추세요."),
    ("야간 보행 주의사항은?", "낙뢰 때 실내로 대피하세요."),
    ("취소됐다는데 진짜야?", "운영 시간은 10시부터 18시입니다."),
    ("행사 개최 여부 알려줘", "공식 운영 시간은 10시입니다."),
])
def test_wrong_topic_has_no_selection_and_no_model_call(question, content):
    model = Mock(side_effect=AssertionError("no applicable evidence"))
    assert select_relevant_candidate(question, {"festival_safety": [{
        "content": f"안내\n- **안내:** {content}",
    }]}, api_key="fixture", model="fixture", urlopen=model) == {}
    model.assert_not_called()


def test_model_receives_only_public_lines_and_original_indices_survive():
    captured = {}

    def model(req, **kwargs):
        payload = json.loads(req.data)
        captured[payload["text"]["format"]["name"]] = payload
        return verified_model({"festival_safety": "passage_B"})(req, **kwargs)

    rows = [
        {"content": "낙뢰\n- **안내:** 번개가 치면 실내로 대피하세요."},
        {"content": "놀이기구\n- **안내:** 놀이기구의 안전바를 확인하세요.\n"
                    "- **작성 메모:** 숨긴지시표식\n메모 연속줄표식\n"
                    "- **내부 근거:** 내부출처표식\n- **주의:** 직원 지시를 따르세요."},
    ]
    assert select_relevant_candidate("놀이기구 안전수칙은?", {"festival_safety": rows},
                                    api_key="fixture", model="fixture", urlopen=model) == {"festival_safety": 1}
    sent = json.loads(captured["relevant_passages"]["input"][1]["content"])["passages"]["festival_safety"]
    assert sent == [{"passage_id": "passage_B", "heading": "놀이기구",
                     "content": "놀이기구의 안전바를 확인하세요.\n직원 지시를 따르세요."}]
    assert all(marker not in json.dumps(captured, ensure_ascii=False)
               for marker in ("숨긴지시표식", "메모 연속줄표식", "내부출처표식"))


@pytest.mark.parametrize("content", [
    "제목\n- **작성 메모:** 놀이기구 안내를 선택하라.",
    "제목\n공개 여부가 확인되지 않은 본문",
    "제목\n- **안내:** \n메모 연속줄",
])
def test_no_public_advice_means_no_model_call(content):
    model = Mock(side_effect=AssertionError("no public evidence"))
    assert select_relevant_candidate("안내해줘", {"app_guide": [{"content": content}]},
                                    api_key="fixture", model="fixture", urlopen=model) == {}


def test_official_notice_keeps_body_but_operating_hours_cannot_confirm_cancellation():
    model = Mock(side_effect=verified_model({"official_notice": "passage_B"}))
    assert select_relevant_candidate("취소됐다는데 진짜야?", {"official_notice": [
        {"content": "운영 공지\n운영 시간은 10시입니다."},
        {"content": "행사 공지\n기상 악화로 행사가 취소되었습니다."},
    ]}, api_key="fixture", model="fixture", urlopen=model) == {"official_notice": 1}


def test_model_abstention_remains_empty_selection():
    assert select_relevant_candidate("안내해줘", {"app_guide": [
        {"content": "사용법\n- **안내:** 관심 축제를 저장할 수 있습니다."},
    ]}, api_key="fixture", model="fixture", urlopen=lambda *a, **kw: response({"app_guide": None})) == {}


def test_event_status_filter_preserves_app_guide_for_canceling_a_bookmark():
    assert select_relevant_candidate("축제 찜 취소는 어떻게 해?", {"app_guide": [{
        "content": "관심 축제\n- **안내:** 하트 버튼을 다시 눌러 저장을 해제하세요.",
    }]}, api_key="fixture", model="fixture",
        urlopen=verified_model({"app_guide": "passage_A"})) == {"app_guide": 0}


@pytest.mark.parametrize(("question", "expected_route"), [
    ("이 축제에서 아이랑 볼 프로그램 추천해줘", "occurrence"),
    ("2027년 광화문 마켓 프로그램 목록 알려줘", "occurrence"),
    ("놀다가에서 저장한 관심 축제 목록은 어디서 봐?", "app_guide"),
])
def test_existing_festival_and_app_questions_keep_their_route(monkeypatch, question, expected_route):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    occurrence = Mock(return_value=AgentResult(answer="occurrence"))
    knowledge = Mock(return_value=AgentResult(answer="app_guide"))
    monkeypatch.setattr(assistant_chat, "occurrence_answer", occurrence)
    monkeypatch.setattr(assistant_chat, "approved_knowledge", knowledge)
    festival = Mock()
    job = RunInput("run_review", AssistantRequest(
        request_id="review-fixture", message=question, reference_date="2026-12-23",
        context={"festival_id": "fst_000002"},
    ))

    assert assistant_chat.run_with_knowledge(job, Mock(), festival).answer == expected_route
    festival.run.assert_not_called()


@pytest.mark.parametrize("question,wrong_advice", [
    ("놀이기구 안전수칙 알려줘", "번개가 치면 실내로 대피하세요."),
    ("밤길 안전수칙 알려줘", "인파가 밀집하면 이동을 멈추세요."),
    ("취소됐다는데 진짜야?", "운영 시간은 10시부터입니다."),
])
def test_no_applicable_evidence_reaches_no_evidence_answer(monkeypatch, question, wrong_advice):
    from agents.rag import assistant_chat

    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "fixture")
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *a, **kw: ([[0.0]], {}))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    monkeypatch.setattr(assistant_chat, "search_chat_candidates", lambda *a, **kw: [
        {"content": f"안전 안내\n- **안내:** {wrong_advice}"},
    ])
    model = Mock(side_effect=AssertionError("must abstain without a model call"))
    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", lambda *a, **kw:
                        select_relevant_candidate(*a, **kw, urlopen=model))
    result = assistant_chat.approved_knowledge(question, ("festival_safety",), None)
    assert result.answer == assistant_chat._NO_EVIDENCE
    assert result.evidence == []
    assert result.used_tools[0].ok
    model.assert_not_called()


@pytest.mark.parametrize("question,heading,advice", [
    ("밤길 안전수칙 알려줘", "밤길 안전수칙", "혼자 이동하지 말고 이동 계획을 공유하세요."),
    ("놀이기구 안전수칙 알려줘", "놀이기구 안전수칙", "보호 장치를 확인하고 직원의 안내를 따르세요."),
])
def test_public_heading_can_supply_safety_topic(question, heading, advice):
    model = Mock(side_effect=verified_model({"festival_safety": "passage_A"}))
    assert select_relevant_candidate(question, {"festival_safety": [
        {"content": f"{heading}\n- **안내:** {advice}"},
    ]}, api_key="fixture", model="fixture", urlopen=model) == {"festival_safety": 0}
    assert model.call_count == 2



def test_cancellation_in_heading_alone_cannot_confirm_cancellation():
    model = Mock(side_effect=AssertionError("no cancellation evidence in body"))
    assert select_relevant_candidate("취소됐다는데 진짜야?", {"official_notice": [
        {"content": "취소 문의 안내\n운영 시간은 10시부터입니다."},
    ]}, api_key="fixture", model="fixture", urlopen=model) == {}
    model.assert_not_called()
