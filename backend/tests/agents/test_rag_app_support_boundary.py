"""Offline app evidence boundaries; these are synthetic, not sealed QA cases."""

import io
import json
from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat
from agents.rag.relevance import select_relevant_candidate


def agreeable_model(quote=None):
    def respond(req, **kwargs):
        payload = json.loads(req.data)
        sent = json.loads(payload["input"][1]["content"])
        if payload["text"]["format"]["name"] == "passage_support":
            data = {cat: {"answerable": True, "support_quote": quote or rows[0]["content"]}
                    for cat, rows in sent["passages"].items()}
        else:
            data = {cat: rows[0]["passage_id"] if rows else None
                    for cat, rows in sent["passages"].items()}
        return io.BytesIO(json.dumps({"status": "completed", "output": [{
            "type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}],
        }]}).encode())
    return Mock(side_effect=respond)


def choose(question, public, *, heading="앱 이용 안내", model=None):
    return select_relevant_candidate(question, {"app_guide": [{
        "content": f"{heading}\n- **안내:** {public}",
    }]}, api_key="fixture", model="fixture", urlopen=model or agreeable_model())


@pytest.mark.parametrize("question,public", [
    ("관심 축제를 엑셀로 내보내려면?", "관심 버튼으로 축제를 저장하세요."),
    ("이용 기록을 인쇄하는 방법은?", "관심 목록에서 축제를 확인하세요."),
    ("내 연락처를 파일로 내려받으려면?", "연락처를 다른 사람에게 공개하지 마세요."),
    ("저장한 경로를 삭제하려면?", "관심 축제에서 하트를 눌러 삭제하세요."),
    ("관심 축제를 저장하는 방법은?", "귀가 경로 저장 버튼을 누르세요."),
    ("관심 축제는 어떻게 공유해?", "관심 버튼을 눌러 저장하세요."),
    ("관심 목록을 PDF로 내려받으려면?", "관심 목록을 CSV로 내려받을 수 있습니다."),
])
def test_wrong_operation_or_object_is_not_evidence_even_if_model_would_agree(question, public):
    model = agreeable_model()
    assert choose(question, public, model=model) == {}
    model.assert_not_called()


@pytest.mark.parametrize("question,public", [
    ("관심 축제는 어떻게 저장해?", "축제 상세의 하트 버튼을 누르면 관심 축제에 저장됩니다."),
    ("찜한 축제를 지우려면?", "관심 목록에서 하트 버튼을 다시 누르면 삭제됩니다."),
    ("관심 목록을 엑셀로 내보내려면?", "관심 목록의 엑셀 내보내기는 제공하지 않습니다."),
    ("이용 기록을 인쇄하려면?", "이용 기록 인쇄 기능은 현재 지원하지 않습니다."),
    ("관심 축제 공유 방법은?", "관심 축제 공유 버튼의 자세한 이용 방법은 검수가 필요합니다."),
    ("저장한 경로를 삭제하려면?", "저장한 귀가 경로는 목록에서 삭제할 수 있습니다."),
    ("앱에서 어떻게 활용해?", "축제 상세에서 운영 정보를 확인하세요."),
    ("관심 축제 저장 방법은?", "축제 상세의 하트 버튼을 눌러 관심 목록에 추가하세요."),
    ("찜한 축제를 지우려면?", "관심 목록의 하트를 해제하세요."),
    ("관심 목록을 엑셀로 내려받으려면?", "관심 목록의 엑셀 내보내기는 지원하지 않습니다."),
    ("저장한 경로를 삭제하려면?", "경로 목록에서 삭제 버튼을 누르세요."),
])
def test_direct_support_and_explicit_limitations_still_reach_selection(question, public):
    model = agreeable_model()
    assert choose(question, public, model=model) == {"app_guide": 0}
    assert model.call_count == 2


def test_heading_cannot_supply_a_missing_export_operation():
    model = agreeable_model()
    assert choose("관심 목록 내보내기 방법은?", "관심 축제 목록을 확인하세요.",
                  heading="관심 목록 내보내기", model=model) == {}
    model.assert_not_called()


def test_quote_about_another_action_is_rejected_after_selection():
    model = agreeable_model("관심 목록을 확인하세요.")
    assert choose("관심 목록을 내보내려면?",
                  "관심 목록을 확인하세요. 관심 목록 내보내기는 지원하지 않습니다.", model=model) == {}
    assert model.call_count == 2


def test_quote_whitespace_is_not_a_reason_to_reject_direct_support():
    model = agreeable_model("관심 축제는\n하트 버튼으로 저장하세요.")
    assert choose("관심 축제 저장 방법은?", "관심 축제는 하트 버튼으로 저장하세요.",
                  model=model) == {"app_guide": 0}


def test_unrelated_only_candidate_returns_no_evidence_and_no_citation(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "fixture")
    monkeypatch.setenv("APP_GUIDE_VERSION", "fixture")
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *a, **kw: ([[0.0]], {}))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    monkeypatch.setattr(assistant_chat, "search_chat_candidates", lambda *a, **kw: [{
        "content": "관심 저장\n- **안내:** 하트 버튼으로 관심 축제를 저장하세요.",
    }])
    model = agreeable_model()
    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", lambda *a, **kw:
                        select_relevant_candidate(*a, **kw, urlopen=model))
    result = assistant_chat.approved_knowledge("이용 기록을 인쇄하려면?", ("app_guide",), None)
    assert result.answer == assistant_chat._NO_EVIDENCE
    assert result.evidence == []
    model.assert_not_called()
