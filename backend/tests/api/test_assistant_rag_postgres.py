"""A06 → real queue → approved pgvector chunk → authorized response evidence."""

import json
import os
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from agents.rag import assistant_chat
from agents.rag.ingest_chat_pack import store_chat_draft
from agents.rag.search import search_chat_candidates, search_chat_evidence, search_chat_review_candidates
from api.jobs.assistant_queue import PostgresAssistantQueue
from api.jobs.assistant_runner import AgentResult, get_runner
from api.jobs.assistant_worker import work_once

from .test_assistant_postgres import database  # noqa: F401
from .test_assistant_worker import QUERY

pytestmark = pytest.mark.db


def _row(db, *, title, status="approved", license_status="verified", effective=True,
         category="companion_safety", stored_category="safety", festival=None, edition=None, app_version=None):
    document_id = uuid4()
    db.execute(text("""
        INSERT INTO public.rag_documents (
            document_id, title, category, source_url, publisher, authored_by, collected_at, festival_id, app_version,
            approval_status, approved_at, effective_from, effective_to, recheck_at, checksum, basis_sources
        ) VALUES (
            :id, :title, :category, :url, '놀다가 운영팀', 'team', now(), :festival, :app_version, :status, now(),
            now() - interval '2 days', now() + :duration * interval '1 day', now() + interval '4 days',
            :checksum, CAST(:bases AS jsonb)
        )
    """), {
        "id": document_id, "title": title, "url": f"https://example.test/guide/{document_id}",
        "status": status, "duration": 1 if effective else -1, "checksum": document_id.hex,
        "category": stored_category, "festival": festival, "app_version": app_version,
        "bases": json.dumps([{"url": "https://example.test/official", "publisher": "검증용 출처",
                              "checked_at": "2026-12-11"}]),
    })
    db.execute(text("""
        INSERT INTO public.rag_chunks (
            chunk_id, document_id, chunk_index, content, embedding, embedding_model, embedding_version, metadata
        ) VALUES (
            :id, :document, 0, :content, array_fill(1.0::real, ARRAY[1024])::vector,
            'text-embedding-3-small', 'isolated-v1', CAST(:metadata AS jsonb)
        )
    """), {
        "id": uuid4(), "document": document_id,
        "content": f"만날 장소\n\n- **안내:** {title}에서는 사람이 많은 공개된 장소에서 만나세요.",
        "metadata": json.dumps({"knowledge_category": category, "license_status": license_status, **(edition or {})}),
    })
    return document_id


def test_approved_rag_appears_in_a06_with_citations(client, database, monkeypatch):
    engine, _, (owner, other), prefix = database
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "isolated-v1")
    monkeypatch.setenv("OPENAI_API_KEY", "isolated-fixture-not-a-key")
    monkeypatch.setenv("ASSISTANT_RAG_LOCAL_REVIEW_PACK", "fixture-preview")
    monkeypatch.setenv("DB_HOST", "db")
    embed_calls = []

    def embed(questions, key, *, timeout):
        embed_calls.extend(questions)
        return [[1.0] * 1024], {}

    def choose_passage(question, groups, *, api_key, model):
        assert list(groups) == ["companion_safety"]
        passage, = groups["companion_safety"]
        assert passage["title"] == "동행 안전 안내"
        return {"companion_safety": 0}

    monkeypatch.setattr(assistant_chat, "embed_texts", embed)
    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", choose_passage)
    root = Path(__file__).resolve().parents[3]
    draft = next((root / "Docs/Step 2/rag/pending").glob("K04_*.md")).read_text(encoding="utf-8")
    section = re.search(r"^## K04-06\. (.+?)^## K04-07", draft, flags=re.M | re.S)
    assert section is not None
    record = {
        "metadata": {"category": "companion_safety", "scope": "global", "author_type": "team",
                     "document_key": "companion-safety-global-ko", "document_version": "fixture-v1",
                     "approval_status": "pending"},
        "chunks": [{"section_id": "K04-06", "content": section[1].strip(),
                    "source_urls": ["https://example.test/official"]}],
    }
    now = datetime.now(timezone.utc)
    with closing(engine.raw_connection()) as raw:
        settings = {
            "title": "동행 안전 안내", "publisher": "놀다가 운영팀", "license_status": "verified",
            "source_url": f"https://example.test/guide/{prefix}",
            "valid_from": (now - timedelta(days=1)).isoformat(),
            "basis_sources": [{"title": "격리 시험 근거", "publisher": "검증용 출처",
                               "url": "https://example.test/official",
                               "checked_at": "2026-12-11T00:00:00+09:00",
                               "recheck_at": (now + timedelta(days=4)).isoformat()}],
        }
        kwargs = {"review": settings, "embedding_version": "isolated-v1", "api_key": "fixture",
                  "embed": lambda texts, _: ([[1.0] * 1024 for text in texts], {})}
        approved, created = store_chat_draft(raw, record, **kwargs)
        assert created
        assert store_chat_draft(raw, record, **kwargs) == (approved, False)
    with engine.begin() as db:
        assert db.execute(text("SELECT approval_status FROM public.rag_documents WHERE document_id = :id"),
                          {"id": approved}).scalar_one() == "pending"
        db.execute(text("""
            UPDATE public.rag_documents SET approval_status = 'approved', approved_at = now()
            WHERE document_id = :id
        """), {"id": approved})
        pending = _row(db, title="미승인 문서", status="pending", license_status="pending_review",
                       edition={"local_review_pack": "fixture-preview"})
        expired = _row(db, title="만료 문서", effective=False)
        unlicensed = _row(db, title="이용허락 미확인", license_status="pending_review")

    queue = PostgresAssistantQueue()

    def ask(question, suffix):
        accepted = client.post(QUERY, headers=owner, json={"message": question, "request_id": prefix + suffix})
        assert accepted.status_code == 202, accepted.text
        url = accepted.json()["status_url"]

        def run(claim):
            job = queue.load(claim)
            assert job is not None
            return get_runner().run(job, lambda node: queue.step(claim, node)), False

        assert work_once(queue, run)
        assert client.get(url, headers=other).status_code == 403
        result = client.get(url, headers=owner)
        assert result.status_code == 200, result.text
        payload = result.json()
        assert payload["run_status"] == "succeeded", payload
        return payload

    try:
        with closing(engine.raw_connection()) as raw:
            preview, = search_chat_review_candidates(
                raw, review_pack="fixture-preview", category="companion_safety",
                query_vector=[1.0] * 1024, as_of=now,
                embedding_model="text-embedding-3-small", embedding_version="isolated-v1",
            )
            assert preview["document_id"] == pending
        question = "처음 만나는 동행이 참가비를 먼저 보내 달래. 동행 안전 안내 알려줘."
        result = ask(question, "-rag")
        assert "선입금을 하지 말고 공식 예매처" in result["answer"]
        assert "미승인" not in result["answer"]
        source, = result["evidence"]
        assert source["ref"] == str(approved)
        assert source["title"] == "동행 안전 안내" and source["authored_by"] == "team"
        assert source["publisher"] == "놀다가 운영팀"
        assert source["source_url"] == "https://example.test/official"
        assert source["references"][0]["url"] == source["source_url"]
        assert source["source_checked_on"] == "2026-12-11"
        assert embed_calls == [question]
        if fixture := os.environ.get("NOLDAGA_RAG_UI_FIXTURE"):
            Path(fixture).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")

        emergency = ask("지금 위협받고 있어요", "-emergency")
        assert "112" in emergency["answer"] and emergency["evidence"] == []
        assert embed_calls == [question]
        rescue = ask("축제장에서 불이 났어요", "-rescue")
        assert "119" in rescue["answer"] and rescue["evidence"] == []
        crowd_rescue = ask("인파에 떠밀려서 빠져나가기 어렵고 숨이 막혀요.", "-crowd")
        assert "119" in crowd_rescue["answer"] and crowd_rescue["evidence"] == []
        assert embed_calls == [question]

        with engine.begin() as db:
            db.execute(text("UPDATE public.rag_documents SET recheck_at = now() - interval '1 hour' WHERE document_id = :id"),
                       {"id": approved})
        missing = ask(question, "-missing")
        assert "공식 자료" in missing["answer"] and missing["evidence"] == []
    finally:
        with engine.begin() as db:
            for doc in (approved, pending, expired, unlicensed):
                db.execute(text("DELETE FROM public.rag_chunks WHERE document_id = :id"), {"id": doc})
                db.execute(text("DELETE FROM public.rag_documents WHERE document_id = :id"), {"id": doc})


def test_rag_failure_preserves_existing_live_answer(monkeypatch):
    from api.jobs.assistant_runner import AssistantRunner, RunInput
    from api.schemas.assistant import AssistantRequest

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "isolated-v1")
    monkeypatch.setenv("OPENAI_API_KEY", "isolated-fixture-not-a-key")

    def embed(*args, **kwargs):
        raise TimeoutError

    class Live:
        def run(self, job, step):
            return AgentResult(answer="기존 혼잡도 응답")

    monkeypatch.setattr(assistant_chat, "embed_texts", embed)
    job = RunInput("run_demo001", AssistantRequest(
        request_id="test-liveness", message="지금 혼잡도랑 축제 안전수칙도 알려줘.",
    ))
    outcome = AssistantRunner(Live()).run(job, lambda _: None)
    assert "기존 혼잡도 응답" in outcome.answer and "지금 확인할 수 없어요" in outcome.answer
    assert outcome.used_tools[0].error_code == "RAG_EMBEDDING_UNAVAILABLE"


def test_rag_search_checks_edition_version_and_common_categories(database):
    engine, _, _, _ = database
    festival_id = "fst_" + uuid4().hex[:20]
    other_id = "fst_" + uuid4().hex[:20]
    docs = []
    with engine.begin() as db:
        for item, region in ((festival_id, "SEOUL"), (other_id, "BUSAN")):
            db.execute(text("""
                INSERT INTO public.festivals
                    (festival_id, title, region_code, category, source_class_level2,
                     review_status, published_at, start_date)
                VALUES (:id, '격리 축제', :region, 'festival', 'EV01', 'approved', now(), '2026-12-11')
            """), {"id": item, "region": region})
        current = _row(db, title="해당 회차", category="festival_guide", stored_category="faq",
                       festival=festival_id, edition={"event_year": 2026, "edition_start_date": "2026-12-11"})
        docs.append(current)
        docs.append(_row(db, title="이전 회차", category="festival_guide", stored_category="faq",
                         festival=festival_id, edition={"event_year": 2025, "edition_start_date": "2025-12-11"}))
        app = _row(db, title="현재 앱 안내", category="app_guide", stored_category="app_guide", app_version="beta-3")
        docs.append(app)
        access = _row(db, title="교통약자 안내", category="accessibility", stored_category="transport_guide")
        seoul = _row(db, title="서울 교통약자 안내", category="accessibility",
                     stored_category="transport_guide", edition={"region": "seoul"})
        safety = _row(db, title="축제 안전 안내", category="festival_safety", stored_category="safety")
        docs.extend((access, seoul, safety))

    try:
        with closing(engine.raw_connection()) as connection:
            connection.execute("SET ROLE noldaga_service")
            def search(category, **scope):
                return search_chat_evidence(connection, category=category, query_vector=[1.0] * 1024,
                                            as_of=datetime.now(timezone.utc), embedding_model="text-embedding-3-small",
                                            embedding_version="isolated-v1", **scope)

            assert search("festival_guide", festival_id=festival_id)["document_id"] == current
            assert search("festival_guide", festival_id=other_id) is None
            assert search("app_guide", app_version="beta-3")["document_id"] == app
            assert search("app_guide", app_version="beta-2") is None
            assert search("accessibility")["document_id"] == access
            rows = search_chat_candidates(
                connection, category="accessibility", query_vector=[1.0] * 1024,
                as_of=datetime.now(timezone.utc), embedding_model="text-embedding-3-small",
                embedding_version="isolated-v1", region="seoul",
            )
            assert {row["document_id"] for row in rows} == {access, seoul}
            assert search("festival_safety")["document_id"] == safety
    finally:
        with engine.begin() as db:
            for doc in docs:
                db.execute(text("DELETE FROM public.rag_chunks WHERE document_id = :id"), {"id": doc})
                db.execute(text("DELETE FROM public.rag_documents WHERE document_id = :id"), {"id": doc})
            db.execute(text("DELETE FROM public.festivals WHERE festival_id IN (:a, :b)"),
                       {"a": festival_id, "b": other_id})


def test_combined_route_uses_existing_protected_answer(monkeypatch):
    from api.jobs.assistant_runner import AssistantRunner, RunInput, UsedTool
    from api.schemas.assistant import AssistantRequest

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    def unexpected(*args, **kwargs):
        pytest.fail("RAG evidence must not accompany a rewritten route answer")

    class Route:
        def run(self, job, step):
            return AgentResult(answer="귀가 경로 응답", route_request_id="rr_fixture01",
                               used_tools=[UsedTool(tool="request_return_route", ok=True)])

    monkeypatch.setattr(assistant_chat, "approved_knowledge", unexpected)
    job = RunInput("run_demo002", AssistantRequest(
        request_id="test-protected-route", message="귀가 경로와 축제 안전수칙 알려줘.",
    ))
    outcome = AssistantRunner(Route()).run(job, lambda _: None)
    assert outcome.route_request_id == "rr_fixture01"
    assert outcome.evidence == []
