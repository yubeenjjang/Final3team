"""Unknown event fallback against the real published catalogue SQL."""

from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from agents.rag.search import resolve_chat_edition
from backend.tests.api.conftest import client  # noqa: F401
from backend.tests.api.test_rag_app_guide_postgres import app_guide_db  # noqa: F401


pytestmark = pytest.mark.db


def test_unknown_event_does_not_inherit_catalogue_selection(app_guide_db):
    engine, _ = app_guide_db
    selected, named = ("fst_" + uuid4().hex[:20] for _ in range(2))
    suffix = "".join(chr(97 + int(c, 16)) for c in uuid4().hex[:8])
    named_title = f"검증{suffix}눈꽃축제"
    with engine.begin() as db:
        for ident, title in ((selected, "검증여의도축제"), (named, named_title)):
            db.execute(text("""
                INSERT INTO public.festivals
                    (festival_id, title, region_code, category, source_class_level2,
                     review_status, published_at, start_date, venue_name)
                VALUES (:id, :title, 'SEOUL', 'festival', 'EV01', 'approved',
                        now() - interval '1 day', '2026-12-01', '선택 축제 시험 장소')
            """), {"id": ident, "title": title})
    try:
        with closing(engine.raw_connection()) as connection:
            now = datetime.now(timezone.utc)
            for question in ("눈꽃 축제 어디서 열려?", "벚꽃 축제 어디서 해?", "1월 눈꽃축제 장소 알려줘"):
                assert resolve_chat_edition(connection, question=question, as_of=now,
                                            festival_id=selected) is None
            for question in ("이 축제 어디서 해?", "장소 알려줘", "축제 언제 끝나?", "행사 장소 어디야?",
                             "축제장 어디야?", "행사장은 어디예요?", "축제장어디야?"):
                assert resolve_chat_edition(connection, question=question, as_of=now,
                                            festival_id=selected) == selected
            assert resolve_chat_edition(connection, question=f"{named_title} 어디서 해?", as_of=now,
                                        festival_id=selected) == named
    finally:
        with engine.begin() as db:
            db.execute(text("DELETE FROM public.festivals WHERE festival_id IN (:a, :b)"),
                       {"a": selected, "b": named})
