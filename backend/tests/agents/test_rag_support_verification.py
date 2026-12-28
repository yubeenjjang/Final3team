"""Selection is not proof that the surviving passage answers the question."""

import io
import json
from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat
from agents.rag.relevance import select_relevant_candidate


def reply(data):
    return io.BytesIO(json.dumps({"status": "completed", "output": [{
        "type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}],
    }]}).encode())


def model_with_support(answerable, quote):
    return Mock(side_effect=[reply({"app_guide": "passage_A"}), reply({
        "app_guide": {"answerable": answerable, "support_quote": quote,
                      "coverage": "direct", "missing_information": []},
    })])


@pytest.mark.parametrize("answerable,quote", [
    (False, None), (True, None), (True, "본문에 없는 내용입니다."), (True, "저장"),
])
def test_unsupported_selection_is_discarded(answerable, quote):
    model = model_with_support(answerable, quote)
    assert select_relevant_candidate("관심 축제는 어떻게 저장해?", {"app_guide": [{
        "content": "관심 저장\n- **안내:** 하트 버튼으로 관심 목록에 저장하세요.",
    }]}, api_key="example", model="fixture", urlopen=model) == {}
    assert model.call_count == 2


def test_direct_public_support_is_required_and_internal_notes_stay_out():
    quote = "하트 버튼으로 관심 목록에 저장하세요."
    model = model_with_support(True, quote)
    assert select_relevant_candidate("관심 축제는 어떻게 저장해?", {"app_guide": [{
        "content": f"관심 저장\n- **안내:** {quote}\n- **작성 메모:** 숨긴지시표식",
    }]}, api_key="example", model="fixture", urlopen=model) == {"app_guide": 0}
    for call in model.call_args_list:
        assert "숨긴지시표식" not in call.args[0].data.decode()


def test_harmful_public_passage_is_excluded_before_any_model_call():
    model = Mock(side_effect=AssertionError("unsafe passage must not reach the model"))
    assert select_relevant_candidate("참가비 안전 안내", {"app_guide": [{
        "content": "안내\n- **안내:** 참가비를 개인 계좌로 송금해 주세요.",
    }]}, api_key="example", model="fixture", urlopen=model) == {}
    model.assert_not_called()


def test_absent_support_reaches_fixed_no_evidence_without_citation(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "example")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "fixture")
    monkeypatch.setenv("APP_GUIDE_VERSION", "fixture")
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *a, **kw: ([[0.0]], {}))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    monkeypatch.setattr(assistant_chat, "search_chat_candidates", lambda *a, **kw: [{
        "content": "관심 저장\n- **안내:** 하트 버튼으로 관심 목록에 저장하세요.",
    }])
    model = model_with_support(False, None)
    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", lambda *a, **kw:
                        select_relevant_candidate(*a, **kw, urlopen=model))
    result = assistant_chat.approved_knowledge("이용 기록 인쇄는 어떻게 해?", ("app_guide",), None)
    assert result.answer == assistant_chat._NO_EVIDENCE
    assert result.evidence == []


def test_verifier_error_does_not_fall_back_to_unverified_selection():
    model = Mock(side_effect=[reply({"app_guide": "passage_A"}), OSError("fixture")])
    with pytest.raises(OSError):
        select_relevant_candidate("저장 방법", {"app_guide": [{
            "content": "관심 저장\n- **안내:** 하트 버튼으로 저장하세요.",
        }]}, api_key="example", model="fixture", urlopen=model)
