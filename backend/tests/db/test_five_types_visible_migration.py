import os

import psycopg
import pytest
from sqlalchemy.engine import make_url

from shared.db.migrate import SQL_DIR


@pytest.mark.db
def test_migration_032_shows_only_recommended_and_conditional_five_types() -> None:
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("마이그레이션 시험에는 TEST_DB_MIGRATION_URL이 필요합니다.")

    up = (SQL_DIR / "032_five_types_visible.sql").read_text()
    down = (SQL_DIR / "032_five_types_visible_down.sql").read_text()
    dsn = make_url(owner_url).set(drivername="postgresql").render_as_string(hide_password=False)

    with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
        db.execute(down, prepare=False)
        db.execute("""
            INSERT INTO public.festivals (festival_id, title, region_code, category, source_class_level2,
                                          review_status, published_at)
            VALUES ('fst_T32001', '032 시험', 'SEOUL', 'event', 'EV03', 'approved', now())
        """)
        rows = [
            ("friends_activity", "candidate", "recommended", None, 80, "program"),
            ("solo", "candidate", "conditional", None, 75, "program"),
            ("family_relaxed", "candidate", "pending", "required_unknown", 15, None),
            ("couple_photo", "candidate", "below", None, 50, None),
            ("pet", "candidate", "excluded", None, 0, None),
        ]
        with db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO public.festival_tags (
                  festival_id, tag, status, decision, pending_reason, score, coverage, answers,
                  rule_id, evidence_field, evidence_quote, source_checksum, verified_by, model,
                  prompt_version, decided_at
                ) VALUES ('fst_T32001', %s, %s, %s, %s, %s, 50, '{"items":[]}'::jsonb, 'v1.2', %s,
                          CASE WHEN %s::text IS NULL THEN NULL ELSE '근거' END, 'b32', 'llm', 'gpt-6.2-sol',
                          'five-types-v1.2', now())
            """, [(tag, status, decision, reason, score, field, field)
                  for tag, status, decision, reason, score, field in rows])

        def visible() -> set[str]:
            db.execute("SET LOCAL ROLE noldaga_app")
            tags = db.execute("SELECT tag FROM public.festival_tags WHERE festival_id = 'fst_T32001'")
            result = {row[0] for row in tags}
            db.execute("RESET ROLE")
            return result

        assert visible() == set()
        db.execute(up, prepare=False)
        db.execute(up, prepare=False)
        assert visible() == {"friends_activity", "solo"}
        db.execute(down, prepare=False)
        assert visible() == set()
        db.execute(up, prepare=False)
        assert visible() == {"friends_activity", "solo"}
