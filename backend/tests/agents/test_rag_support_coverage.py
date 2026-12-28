"""Document-neutral coverage checks; model semantics still need live QA."""

import io
import json
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat
from agents.rag.relevance import select_relevant_candidate


def controlled_model(*, coverage="direct", missing=(), quote=None, mutate=None):
    def respond(req, **kwargs):
        payload = json.loads(req.data)
        sent = json.loads(payload["input"][1]["content"])
        if payload["text"]["format"]["name"] == "passage_support":
            data = {}
            for category, rows in sent["passages"].items():
                item = {"answerable": True, "support_quote": quote or rows[0]["content"],
                        "coverage": coverage, "missing_information": list(missing)}
                if mutate:
                    mutate(item)
                data[category] = item
        else:
            data = {category: rows[0]["passage_id"] if rows else None
                    for category, rows in sent["passages"].items()}
        return io.BytesIO(json.dumps({"status": "completed", "output": [{
            "type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}],
        }]}).encode())
    return Mock(side_effect=respond)


def choose(question, public, *, category="app_guide", model=None):
    return select_relevant_candidate(question, {category: [{
        "content": f"공개 안내\n- **안내:** {public}",
    }]}, api_key="fixture", model="fixture", urlopen=model or controlled_model())


@pytest.mark.parametrize("category", [
    "app_guide", "festival_safety", "companion_safety", "accessibility", "official_notice",
])
@pytest.mark.parametrize("coverage,missing", [
    ("related", ()), ("partial", ("질문의 조건",)), ("none", ()),
    ("direct", ("요청한 결과",)),
])
def test_positive_boolean_cannot_override_incomplete_coverage(category, coverage, missing):
    model = controlled_model(coverage=coverage, missing=missing)
    assert choose("질문에서 요청한 결과를 확인할 수 있나요?", "일반적인 이용 안내입니다.",
                  category=category, model=model) == {}
    assert model.call_count == 2


def reviewed_text(fragment):
    path = Path(__file__).resolve().parents[3] / "Docs/Step 2/rag/pending/manifest.json"
    docs = json.loads(path.read_text(encoding="utf-8"))["documents"]
    return next(section["public_text"] for doc in docs for section in doc["sections"]
                if fragment in section.get("public_text", ""))


@pytest.mark.parametrize("question,fragment", [
    ("계정을 삭제하려면?", "마이페이지의 회원 탈퇴"),
    ("신고하면 채팅 내용이 저장돼?", "신고 접수만으로 채팅 본문이 계속 보관"),
    ("상대를 차단하면 채팅방이 지워져?", "두 사람의 1:1 채팅방은 닫혀요"),
])
def test_actual_k05_synonyms_are_not_preempted_by_word_rules(question, fragment):
    model = controlled_model()
    assert choose(question, reviewed_text(fragment), model=model) == {"app_guide": 0}
    assert model.call_count == 2


@pytest.mark.parametrize("public", [
    "이용 기록 인쇄 기능은 현재 지원하지 않습니다.",
    "서류 발급 조건은 해당 행사의 공식 안내에서 확인해야 하며 이 공통 자료로 확인할 수 없습니다.",
])
def test_explicit_limitations_can_remain_direct_support(public):
    assert choose("제공 여부를 확인할 수 있나요?", public) == {"app_guide": 0}


@pytest.mark.parametrize("mutate", [
    lambda item: item.pop("coverage"),
    lambda item: item.pop("missing_information"),
    lambda item: item.update(coverage="maybe"),
    lambda item: item.update(missing_information="없음"),
    lambda item: item.update(missing_information=[None]),
    lambda item: item.update(missing_information=[""]),
    lambda item: item.update(answerable="true"),
])
def test_invalid_or_legacy_verdicts_fail_closed(mutate):
    with pytest.raises(ValueError, match="invalid support judgement"):
        choose("질문", "공개된 안내 문구입니다.", model=controlled_model(mutate=mutate))


@pytest.mark.parametrize("quote", ["본문에 없는 문장입니다.", "저장"])
def test_direct_coverage_still_requires_an_actual_quote(quote):
    assert choose("질문", "관심 축제를 저장하세요.", model=controlled_model(quote=quote)) == {}


def test_quote_whitespace_can_differ_without_inventing_words():
    assert choose("관심 축제 저장 방법은?", "관심 축제는 하트 버튼으로 저장하세요.",
                  model=controlled_model(quote="관심 축제는\n하트 버튼으로 저장하세요.")) == {"app_guide": 0}


def test_related_only_evidence_reaches_fixed_no_evidence(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "fixture")
    monkeypatch.setenv("APP_GUIDE_VERSION", "fixture")
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *a, **kw: ([[0.0]], {}))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    monkeypatch.setattr(assistant_chat, "search_chat_candidates", lambda *a, **kw: [{
        "content": "관심 저장\n- **안내:** 하트 버튼으로 관심 축제를 저장하세요.",
    }])
    model = controlled_model(coverage="related")
    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", lambda *a, **kw:
                        select_relevant_candidate(*a, **kw, urlopen=model))
    result = assistant_chat.approved_knowledge("이용 기록을 인쇄하려면?", ("app_guide",), None)
    assert result.answer == assistant_chat._NO_EVIDENCE
    assert result.evidence == []


def test_support_call_schema_requires_coverage_and_gaps():
    model = controlled_model()
    choose("질문", "공개된 안내 문구입니다.", model=model)
    payload = json.loads(model.call_args_list[1].args[0].data)
    spec = payload["text"]["format"]["schema"]["properties"]["app_guide"]
    assert set(spec["required"]) == {"answerable", "support_quote", "coverage", "missing_information"}
    assert payload["max_output_tokens"] == 500
