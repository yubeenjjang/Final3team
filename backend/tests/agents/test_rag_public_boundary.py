"""Public RAG must keep review drafts and untraceable PDF evidence out."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat
from agents.safety_gate import EMERGENCY_NOTICE
from api.jobs.assistant_runner import RunInput
from api.schemas.assistant import AssistantRequest


@pytest.mark.parametrize("host", ["db", "localhost"])
def test_public_knowledge_does_not_forward_review_pack(monkeypatch, host):
    monkeypatch.setenv("OPENAI_API_KEY", "example")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "test")
    monkeypatch.setenv("DB_HOST", host)
    monkeypatch.setenv("ASSISTANT_RAG_LOCAL_REVIEW_PACK", "pdf-v13-local-review")
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *a, **kw: ([[0.0] * 1024], 0))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", lambda: MagicMock())
    search = Mock(return_value=[])
    monkeypatch.setattr(assistant_chat, "search_chat_candidates", search)

    result = assistant_chat.approved_knowledge("동행 참가비 안전 안내", ("companion_safety",), None)

    search.assert_called_once()
    assert search.call_args.kwargs.get("local_review_pack") is None
    assert result.evidence == []


def pdf_row():
    return {
        "document_id": "doc_public_pdf", "title": "시험 안전 안내", "publisher": "시험 기관",
        "authored_by": "team", "source_url": "https://example.org/document",
        "basis_sources": [{"title": "선택 청크 근거", "publisher": "시험 기관",
                           "url": "https://example.org/chunk", "checked_at": "2026-12-01"}],
        "chunk_source_urls": ["https://example.org/chunk"],
        "content": "K04-01 안전 안내\n- **안내:** 확인된 안전 수칙을 안내합니다.",
        "pdf_section": "K04-01 / PDF 1쪽",
    }


@pytest.mark.parametrize("urls", [[], ["https://example.org/unregistered"], ["http://example.org/chunk"]])
def test_public_pdf_without_usable_chunk_reference_is_abstained(urls):
    row = pdf_row()
    row["chunk_source_urls"] = urls
    evidence = assistant_chat._as_evidence(row, "companion_safety", datetime.now(timezone.utc))
    assert evidence is None


def test_public_pdf_keeps_the_valid_selected_chunk_reference():
    evidence = assistant_chat._as_evidence(pdf_row(), "companion_safety", datetime.now(timezone.utc))
    assert evidence is not None
    assert evidence.source_url == "https://example.org/chunk"
    assert [ref.url for ref in evidence.references] == ["https://example.org/chunk"]
    assert evidence.references[0].checked_on.isoformat() == "2026-12-01"


@pytest.mark.parametrize("enabled", ["true", "false"])
def test_emergency_precedes_review_search_and_unavailable_services(monkeypatch, enabled):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", enabled)
    monkeypatch.setenv("ASSISTANT_RAG_LOCAL_REVIEW_PACK", "pdf-v13-local-review")
    monkeypatch.setenv("DB_HOST", "db")
    blocked = {}
    for name in ("classify_knowledge", "approved_knowledge", "embed_texts", "search_chat_candidates"):
        blocked[name] = Mock(side_effect=AssertionError("emergency must precede retrieval"))
        monkeypatch.setattr(assistant_chat, name, blocked[name])
    database = Mock(side_effect=AssertionError("emergency must precede database access"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", database)
    festival = Mock()
    festival.run.side_effect = AssertionError("emergency must precede legacy runner")
    job = RunInput("run_rag_boundary", AssistantRequest(
        request_id="rag-boundary-emergency", message="지금 위협을 받고 있어요",
    ))

    result = assistant_chat.run_with_knowledge(job, lambda _: None, festival)

    assert result.answer == EMERGENCY_NOTICE
    assert result.evidence == []
    assert result.used_tools == []
    for call in blocked.values():
        call.assert_not_called()
    database.assert_not_called()
    festival.run.assert_not_called()
