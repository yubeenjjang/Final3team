"""A85 앱 사용법(app_guide) 개정본 — 배포 시각 전후 검색 경계 (실제 PostgreSQL, 001~033 적용 일회용 DB).

앱 사용법은 축제가 없는 문서(festival_id NULL, app_version 필수)라서 축제 문서 시험과 따로 확인한다.
- 새 판 effective_from = 배포 시각이면, 배포 직전까지 옛 판·배포 시각부터 새 판만 검색된다.
- 새 판 effective_from이 비어 있으면 승인 시각에 옛 판이 닫힌다(배포 전 승인 시 옛 안내가 바로 사라지는 위험).
- 앱 사용법 승인은 같은 doc_key의 축제 문서를 닫지 않는다(festival_id 범위 분리).

`agents/rag/search.py`의 SEARCH_SQL은 아직 축제 문서(festival_id = ?)만 찾는다. 아래 검색 조건은
앱 사용법 검색이 따라야 할 노출 조건(승인·효력 기간·임베딩 판)을 축제 문서와 같게 두고 축제 조건만 바꾼 것이다.
"""

import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url

from api.auth.tokens import issue_access_token
from api.ingestion.db import create_ingestion_engine
from api.providers.route_base import KST
from shared.db import session as sessions

pytestmark = pytest.mark.db
ADMIN = "/api/v1/admin/rag-documents"
MODEL, VERSION = "text-embedding-3-small", "v1"
_APP_GUIDE_SEARCHABLE = text("""
    SELECT c.document_id FROM public.rag_chunks c
    JOIN public.rag_documents d ON d.document_id = c.document_id
    WHERE d.approval_status = 'approved' AND d.festival_id IS NULL AND d.category = 'app_guide'
      AND (d.effective_from IS NULL OR d.effective_from <= :as_of)
      AND (d.effective_to IS NULL OR :as_of < d.effective_to)
      AND c.embedding_model = :model AND c.embedding_version = :version
""")


@pytest.fixture
def app_guide_db(client, monkeypatch, use_user_db):
    service_engine = create_ingestion_engine(make_url(os.environ["TEST_DB_URL"]))
    user_engine = use_user_db(make_url(os.environ["TEST_DB_APP_URL"]))

    @event.listens_for(service_engine, "begin")
    def set_service_role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE noldaga_service")

    monkeypatch.setattr(sessions, "_service_engine", lambda: service_engine)
    monkeypatch.setenv("AUTH_PROVIDER", "db")
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    monkeypatch.setenv("JWT_SECRET", "rag-app-guide-db-fixture-signing-value-for-tests")
    actor = uuid4()
    try:
        with service_engine.begin() as db:
            db.execute(text("INSERT INTO public.users (user_id, email, password_hash) VALUES (:id, :email, '!')"),
                       {"id": actor, "email": f"{actor}@example.test"})
            db.execute(text("INSERT INTO public.profiles (user_id, role) VALUES (:id, 'operator')"), {"id": actor})
        token = issue_access_token(actor, "operator", datetime.now(KST), 300)
        yield service_engine, {"Authorization": f"Bearer {token}"}
    finally:
        client.portal.call(user_engine.dispose)
        service_engine.dispose()


def _insert(db, *, doc_key, app_version, effective_from=None, festival_id=None, category="app_guide"):
    """앱 사용법은 판마다 커밋 고정 주소가 달라지므로 주소를 매번 새로 만든다."""
    document_id = uuid4()
    db.execute(text("""
        INSERT INTO public.rag_documents
          (document_id, festival_id, title, category, source_url, authored_by, app_version, doc_key,
           effective_from, collected_at, checksum)
        VALUES (:id, :festival, '동행 기능 사용법', :category, :url, 'team', :app_version, :doc_key,
                :effective_from, now(), :checksum)
    """), {"id": document_id, "festival": festival_id, "category": category,
           "url": f"https://example.test/app-guide/{uuid4().hex}", "app_version": app_version,
           "doc_key": doc_key, "effective_from": effective_from, "checksum": document_id.hex})
    db.execute(text("""
        INSERT INTO public.rag_chunks (chunk_id, document_id, chunk_index, content, embedding,
                                      embedding_model, embedding_version)
        VALUES (:chunk, :id, 0, '시험 본문', array_fill(0.01::real, ARRAY[1024])::vector, :model, :version)
    """), {"chunk": uuid4(), "id": document_id, "model": MODEL, "version": VERSION})
    return document_id


def _approve(client, headers, document_id):
    return client.post(f"{ADMIN}/{document_id}/review", headers=headers, json={
        "decision": "approve", "checksum": document_id.hex,
    })


def _searchable(engine, as_of, mine):
    # 앱 사용법은 축제와 무관한 전역 문서라 다른 시험이 남긴 행과 섞이지 않게 이 시험의 문서만 본다.
    with engine.connect() as db:
        found = set(db.execute(_APP_GUIDE_SEARCHABLE, {"as_of": as_of, "model": MODEL, "version": VERSION}).scalars())
    return found & set(mine)


def _effective_to(engine, document_id):
    with engine.connect() as db:
        return db.scalar(text("SELECT effective_to FROM public.rag_documents WHERE document_id = :id"),
                         {"id": document_id})


def test_app_guide_revision_switches_at_deploy_time(client, app_guide_db):
    engine, headers = app_guide_db
    doc_key = f"app-guide-companion-{uuid4().hex[:8]}"
    deploy = datetime.now(KST) + timedelta(days=1)
    with engine.begin() as db:
        old = _insert(db, doc_key=doc_key, app_version="0.1.0")
        new = _insert(db, doc_key=doc_key, app_version="0.2.0", effective_from=deploy)

    assert _approve(client, headers, old).status_code == 200
    response = _approve(client, headers, new)
    assert response.status_code == 200
    # 주소가 달라도 같은 doc_key의 옛 판을 배포 시각에 닫는다.
    assert response.json()["superseded_document_ids"] == [str(old)]
    assert _effective_to(engine, old) == deploy

    mine = (old, new)
    now = datetime.now(KST)
    assert _searchable(engine, now, mine) == {old}, "배포 전 승인 직후에도 옛 사용법이 계속 검색되어야 한다"
    assert _searchable(engine, deploy - timedelta(microseconds=1), mine) == {old}
    assert _searchable(engine, deploy, mine) == {new}, "배포 시각부터는 새 사용법만 검색되어야 한다"
    assert _searchable(engine, deploy + timedelta(days=30), mine) == {new}


def test_app_guide_revision_without_effective_from_closes_old_at_approval(client, app_guide_db):
    engine, headers = app_guide_db
    doc_key = f"app-guide-companion-{uuid4().hex[:8]}"
    with engine.begin() as db:
        old = _insert(db, doc_key=doc_key, app_version="0.1.0")
        new = _insert(db, doc_key=doc_key, app_version="0.2.0")

    assert _approve(client, headers, old).status_code == 200
    assert _searchable(engine, datetime.now(KST), (old, new)) == {old}, "새 판 승인 전에는 옛 판만 검색된다"
    response = _approve(client, headers, new)
    assert response.status_code == 200
    body = response.json()
    assert body["superseded_document_ids"] == [str(old)]
    approved_at = datetime.fromisoformat(body["approved_at"])
    # 효력 시작일이 없으면 승인 시각이 경계가 된다 → 앱 배포 전에 승인하면 옛 사용법이 그 순간 사라진다.
    assert _effective_to(engine, old) == approved_at
    after = datetime.now(KST)
    assert _searchable(engine, after, (old, new)) == {new}


def test_app_guide_approval_does_not_close_festival_document_with_same_key(client, app_guide_db):
    engine, headers = app_guide_db
    doc_key = f"companion-guide-{uuid4().hex[:8]}"
    festival = "fst_" + uuid4().hex[:20]
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO public.festivals
              (festival_id, title, region_code, category, source_class_level2, review_status, published_at)
            VALUES (:id, '합성 축제', 'SEOUL', 'festival', 'EV01', 'approved', now())
        """), {"id": festival})
        festival_doc = _insert(db, doc_key=doc_key, app_version=None, festival_id=festival, category="faq")
        guide = _insert(db, doc_key=doc_key, app_version="0.2.0")

    assert _approve(client, headers, festival_doc).status_code == 200
    response = _approve(client, headers, guide)
    assert response.status_code == 200
    assert response.json()["superseded_document_ids"] == []
    assert _effective_to(engine, festival_doc) is None
