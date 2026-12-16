"""Common safety RAG must keep approval, scope, and provenance boundaries."""

import io
import json
from datetime import datetime
from unittest.mock import patch

import pytest

from agents.rag.safety_question import (
    answer_common_safety_question, answer_from_safety_retrieval,
    generate_openai_safety_answer, retrieve_common_safety_question,
)
from agents.rag.search import search_common_safety_evidence


AS_OF = datetime.fromisoformat("2026-12-11T10:00:00+09:00")
VECTOR = [0.0] * 1024
BASE = {"title": "기관 안전 안내", "publisher": "공공기관",
        "url": "https://example.org/safety", "checked_at": AS_OF.isoformat(),
        "recheck_at": "2027-01-01T00:00:00+09:00"}
TEAM = {"chunk_id": "C1", "document_id": "D1", "festival_id": None,
        "source_url": "https://github.com/example/safety", "publisher": "놀다가",
        "content": "안전한 곳으로 이동합니다.", "authored_by": "team",
        "basis_sources": [BASE]}
OFFICIAL = {"chunk_id": "C2", "document_id": "D2", "festival_id": None,
            "source_url": "https://example.org/guide", "publisher": "공공기관",
            "content": "신고 절차", "authored_by": "source", "basis_sources": None}


def test_search_restricts_approval_common_safety_effective_and_embedding():
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, params):
            self.sql, self.params = sql, params

        def fetchall(self):
            return [("C1", "D1", None, TEAM["source_url"], "놀다가", None,
                     None, None, TEAM["content"], 0.1, "team", [BASE])]

    class Connection:
        cursor_value = Cursor()

        def cursor(self):
            return self.cursor_value

    connection = Connection()
    rows = search_common_safety_evidence(
        connection, query_vector=VECTOR, as_of=AS_OF,
        embedding_model="text-embedding-3-small", embedding_version="v1",
    )
    sql = connection.cursor_value.sql
    assert "d.approval_status = 'approved'" in sql
    assert "d.festival_id IS NULL" in sql
    assert "d.category = 'safety'" in sql
    assert "d.authored_by IN ('source', 'team')" in sql
    assert "d.effective_to" in sql and "c.embedding_version = %s" in sql
    assert rows[0]["basis_sources"] == [BASE]


def test_retrieval_checks_provenance_before_answer():
    with (patch("agents.rag.safety_question.embed_texts", return_value=([VECTOR], {"total_tokens": 3})),
          patch("agents.rag.safety_question.search_common_safety_evidence", return_value=[TEAM]) as search):
        result = retrieve_common_safety_question(
            object(), question="안전 수칙?", as_of=AS_OF,
            embedding_version="v1", api_key="test-key",
        )
    assert result["candidates"] == [TEAM]
    assert search.call_args.kwargs["as_of"] == AS_OF
    for bad in ({**TEAM, "festival_id": "fst_123456"},
                {**TEAM, "basis_sources": None},
                {**TEAM, "basis_sources": [{**BASE, "url": "http://example.org"}]},
                {**TEAM, "authored_by": "llm_draft"}):
        with (patch("agents.rag.safety_question.embed_texts", return_value=([VECTOR], {})),
              patch("agents.rag.safety_question.search_common_safety_evidence", return_value=[bad])):
            with pytest.raises(ValueError):
                retrieve_common_safety_question(
                    object(), question="안전 수칙?", as_of=AS_OF,
                    embedding_version="v1", api_key="test-key",
                )


def test_answer_labels_team_and_official_and_keeps_basis_link():
    retrieval = {"status": "candidates", "candidates": [TEAM, OFFICIAL]}
    result = answer_from_safety_retrieval(
        retrieval, question="안전 수칙?",
        generate=lambda *_: {"decision": "answer", "answer": "안전 안내", "citation_ids": ["D1", "D2", "D1"]},
    )
    assert result["citation_ids"] == ["D1", "D2"]
    assert result["sources"][0]["label"] == "놀다가 운영 수칙"
    assert result["sources"][0]["basis_sources"] == [BASE]
    assert result["sources"][1]["label"] == "공식 안내(공공기관)"
    assert result["sources"][1]["basis_sources"] == []


def test_no_evidence_never_calls_generator_and_invalid_citation_fails():
    def fail(*_):
        raise AssertionError("generator must not run")

    empty = answer_from_safety_retrieval(
        {"status": "no_evidence", "candidates": []}, question="안전 수칙?", generate=fail,
    )
    assert empty["decision"] == "abstain" and empty["sources"] == []
    with pytest.raises(ValueError, match="cites"):
        answer_from_safety_retrieval(
            {"status": "candidates", "candidates": [TEAM]}, question="안전 수칙?",
            generate=lambda *_: {"decision": "answer", "answer": "추측", "citation_ids": ["D9"]},
        )


def test_emergency_skips_embedding_search_and_model():
    with patch("agents.rag.safety_question.retrieve_common_safety_question",
               side_effect=AssertionError("retrieval must not run")):
        result = answer_common_safety_question(
            None, question="모르는 사람이 저를 따라와요", as_of=AS_OF,
            embedding_version="v1", api_key="test-key",
            generate=lambda *_: pytest.fail("model must not run"),
        )
    assert result["decision"] == "emergency"
    assert "112" in result["answer"]
    assert result["sources"] == []


def test_normal_safety_question_checks_citations_after_generation():
    retrieval = {"status": "candidates", "candidates": [TEAM],
                 "embedding_model": "text-embedding-3-small", "embedding_version": "v1"}
    with patch("agents.rag.safety_question.retrieve_common_safety_question",
               return_value=retrieval):
        result = answer_common_safety_question(
            None, question="동행 안전 수칙?", as_of=AS_OF,
            embedding_version="v1", api_key="test-key",
            generate=lambda *_: {"decision": "answer", "answer": "안전한 곳으로 이동하세요.",
                                 "citation_ids": ["D1"]},
        )
    assert result["decision"] == "answer"
    assert result["sources"][0]["basis_sources"] == [BASE]


def test_generator_sends_only_checked_safety_evidence_and_disables_storage():
    seen = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.close()

    def fake_open(request, timeout):
        seen["payload"] = json.loads(request.data)
        seen["timeout"] = timeout
        body = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps({"decision": "answer",
                "answer": "안전 안내", "citation_ids": ["D1"], "reason": "source"})}]}]}
        return Response(json.dumps(body).encode())

    result = generate_openai_safety_answer(
        "안전 수칙?", [TEAM], api_key="test-key", urlopen=fake_open,
    )
    assert result["citation_ids"] == ["D1"]
    assert seen["payload"]["store"] is False
    assert seen["payload"]["text"]["format"]["strict"] is True
    evidence = json.loads(seen["payload"]["input"][1]["content"])["evidence"]
    assert evidence[0]["source_label"] == "놀다가 운영 수칙"
    assert evidence[0]["basis_sources"] == [BASE]
