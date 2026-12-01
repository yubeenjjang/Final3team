import os

import psycopg
import pytest
from sqlalchemy.engine import make_url

from shared.db.migrate import SQL_DIR


@pytest.mark.db
def test_migration_031_publishes_and_rolls_back_only_eligible_rows() -> None:
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("마이그레이션 시험에는 TEST_DB_MIGRATION_URL이 필요합니다.")

    up = (SQL_DIR / "031_public_events.sql").read_text()
    down = (SQL_DIR / "031_public_events_down.sql").read_text()
    dsn = make_url(owner_url).set(drivername="postgresql").render_as_string(hide_password=False)

    with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
        db.execute(down, prepare=False)
        fixture = [
            ("fst_T31001", "festival", "EV01", "approved", True),
            ("fst_T31002", "performance", "EV02", "pending", False),
            ("fst_T31003", "event", "EV03", "pending", False),
            ("fst_T31004", "performance", "EV02", "hidden", False),
            ("fst_T31005", "event", "EV03", "approved", True),
            ("fst_T31006", "event", "EV03", "pending", True),
            ("fst_T31007", "festival", "EV01", "pending", False),
            ("fst_T31008", "unknown", "EV99", "pending", False),
            ("fst_T31008R", "event", "EV03", "pending", False),
            ("fst_T31009", "event", "EV03", "pending", False),
            ("fst_T31010", "performance", "EV02", "pending", False),
        ]
        ids = [row[0] for row in fixture]
        with db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO public.festivals
                    (festival_id, title, region_code, category, source_class_level2, review_status, published_at)
                VALUES (%s, '031 시험', 'SEOUL', %s, %s, %s, CASE WHEN %s THEN now() END)
            """, fixture)
        db.execute("""
            INSERT INTO public.festival_review_queue (festival_id, reason, approval_status)
            VALUES ('fst_T31008R', 'conflict', 'rejected')
        """)
        db.execute("""
            INSERT INTO public.data_sources (source_id, name, scope, is_realtime)
            VALUES ('tourapi', '031 시험 원본', 'national', false) ON CONFLICT DO NOTHING
        """)
        db.execute("""
            INSERT INTO public.festival_sources (festival_id, source_id, source_item_id, raw_checksum, fetched_at)
            SELECT festival_id, 'tourapi', festival_id, 'test', now() FROM public.festivals
            WHERE festival_id = ANY(%s)
        """, (ids,))

        def visible() -> tuple[set[str], set[str]]:
            db.execute("SET LOCAL ROLE noldaga_app")
            rows = db.execute("SELECT festival_id FROM public.festivals WHERE festival_id = ANY(%s)", (ids,))
            sources = db.execute("SELECT festival_id FROM public.festival_sources WHERE festival_id = ANY(%s)", (ids,))
            db.execute("RESET ROLE")
            return {row[0] for row in rows}, {row[0] for row in sources}

        before = db.execute("""
            SELECT festival_id, review_status, published_at FROM public.festivals
            WHERE festival_id = ANY(%s) ORDER BY festival_id
        """, (ids,)).fetchall()
        assert visible() == ({"fst_T31001"}, {"fst_T31001"})

        db.execute(up, prepare=False)
        db.execute(up, prepare=False)
        opened = {"fst_T31002", "fst_T31003", "fst_T31009", "fst_T31010"}
        expected = opened | {"fst_T31001", "fst_T31005"}
        assert visible() == (expected, expected)
        tracked = db.execute("""
            SELECT festival_id FROM public.festival_change_history
            WHERE field = 'publication_migration' AND after_value->>'migration' = '031'
              AND festival_id = ANY(%s)
        """, (ids,)).fetchall()
        assert len(tracked) == len(opened) and {row[0] for row in tracked} == opened

        db.execute("UPDATE public.festivals SET review_status = 'hidden' WHERE festival_id = 'fst_T31009'")
        db.execute("""
            INSERT INTO public.festival_change_history (festival_id, field, after_value, actor, changed_at)
            VALUES ('fst_T31010', 'review_decision', '{"decision":"approve"}', 'admin', now())
        """)
        db.execute(down, prepare=False)
        assert visible() == ({"fst_T31001"}, {"fst_T31001"})
        after = db.execute("""
            SELECT festival_id, review_status, published_at FROM public.festivals
            WHERE festival_id = ANY(%s) ORDER BY festival_id
        """, (ids,)).fetchall()
        assert after[:-2] == before[:-2]
        assert [(row[0], row[1], row[2] is not None) for row in after[-2:]] == [
            ("fst_T31009", "hidden", True), ("fst_T31010", "approved", True),
        ]
        assert db.execute("""
            SELECT count(*) FROM public.festival_change_history
            WHERE field = 'publication_migration' AND after_value->>'migration' = '031'
              AND festival_id = ANY(%s)
        """, (ids,)).fetchone() == (0,)
