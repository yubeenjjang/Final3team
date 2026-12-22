"""Pending ingest -> A85 -> partial replacement -> A06, on a disposable DB.

The replacement SQL is owned by yejin ae29bdf and must be included when running.
No embedding provider or model is called.
"""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import secrets
from uuid import uuid4

import pytest
from sqlalchemy import text

from agents.rag import assistant_chat
from agents.rag.ingest_pending import store_pending_document
from agents.rag.search import CHAT_SEARCH_SQL, search_chat_candidates
from api.jobs.assistant_queue import PostgresAssistantQueue
from api.jobs.assistant_runner import get_runner
from api.jobs.assistant_worker import work_once
from backend.tests.api.conftest import client  # noqa: F401
from backend.tests.api.test_rag_app_guide_postgres import app_guide_db  # noqa: F401


pytestmark = [pytest.mark.db, pytest.mark.skipif(
    "replacement_chunk.metadata" not in CHAT_SEARCH_SQL,
    reason="Requires yejin ae29bdf replacement search before the combined DB test",
)]


def test_pending_approval_replacement_reaches_a06(client, app_guide_db, monkeypatch):
    engine, operator = app_guide_db
    tag = uuid4().hex[:12]
    version = "approval-flow-" + tag
    now = datetime.now(timezone.utc)
    model = "text-embedding-3-small"
    basis = {"title": "시험 공식 근거", "publisher": "시험 기관",
             "url": "https://example.test/official", "checked_at": (now-timedelta(days=1)).isoformat(),
             "recheck_at": (now+timedelta(days=7)).isoformat()}
    old_key, new_key = "old-"+tag, "new-"+tag
    old_sections = [("K04-01", "이전 선입금 안내"), ("K04-02", "계속 유지할 공개장소 안내")]
    new_sections = [("K04-03", "선입금하지 말고 공식 예매처를 확인하세요.")]

    def ingest(key, sections, replacement=False):
        metadata = [{"section_id": sid, "knowledge_category": "companion_safety",
                     "license_status": "verified", "source_urls": [basis["url"]],
                     **({"supersedes": [old_key], "retired_section_ids": ["K04-01"]} if replacement else {})}
                    for sid, _ in sections]
        with closing(engine.raw_connection()) as raw:
            ident, created = store_pending_document(
                raw, festival_id=None, title=key, category="safety",
                source_url=f"https://example.test/{key}", publisher="놀다가 운영팀",
                published_at=None, effective_from=now-timedelta(days=1), effective_to=None,
                collected_at=now, chunks=[f"{sid} 안내\n- **안내:** {body}" for sid, body in sections],
                embeddings=[[1.0]*1024 for _ in sections], embedding_model=model,
                embedding_version=version, doc_key=key, basis_sources=[basis],
                authored_by="team", chunk_metadata=metadata)
        assert created
        return ident

    def approve(ident):
        with engine.connect() as db:
            checksum = db.scalar(text("SELECT checksum FROM public.rag_documents WHERE document_id=:id"), {"id": ident})
        response = client.post(f"/api/v1/admin/rag-documents/{ident}/review", headers=operator,
                               json={"decision": "approve", "checksum": checksum})
        assert response.status_code == 200, response.text

    def search():
        with closing(engine.raw_connection()) as raw:
            return search_chat_candidates(raw, category="companion_safety", query_vector=[1.0]*1024,
                as_of=datetime.now(timezone.utc), embedding_model=model, embedding_version=version)

    old = ingest(old_key, old_sections)
    assert search() == []
    approve(old)
    assert {row["section_id"] for row in search()} == {"K04-01", "K04-02"}
    new = ingest(new_key, new_sections, replacement=True)
    assert {row["section_id"] for row in search()} == {"K04-01", "K04-02"}
    approve(new)
    assert {row["section_id"] for row in search()} == {"K04-02", "K04-03"}
    with engine.connect() as db:
        assert db.scalar(text("SELECT approval_status FROM public.rag_documents WHERE document_id=:id"), {"id": old}) == "approved"

    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", version)
    monkeypatch.setenv("OPENAI_API_KEY", "example")
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", secrets.token_hex(32))
    monkeypatch.delenv("ASSISTANT_FESTIVAL_RUNNER", raising=False)
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *a, **kw: ([[1.0]*1024], {}))

    def select(question, groups, **kwargs):
        rows = groups["companion_safety"]
        return {"companion_safety": next(i for i,r in enumerate(rows) if str(r["document_id"]) == str(new))}

    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", select)
    accepted = client.post("/api/v1/assistant/query", headers=operator, json={
        "request_id": "rag-approval-"+tag, "message": "동행 참가비 선입금 안전 안내 알려줘"})
    assert accepted.status_code == 202, accepted.text
    queue = PostgresAssistantQueue()

    def run(claim):
        job = queue.load(claim)
        assert job is not None
        return get_runner().run(job, lambda step: queue.step(claim, step)), False

    assert work_once(queue, run)
    result = client.get(accepted.json()["status_url"], headers=operator)
    assert result.status_code == 200
    body = result.json()
    assert body["run_status"] == "succeeded", body
    assert "선입금하지 말고 공식 예매처" in body["answer"]
    assert [e["ref"] for e in body["evidence"]] == [str(new)]
    assert body["evidence"][0]["source_url"] == basis["url"]
