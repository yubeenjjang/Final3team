import os

import psycopg
import pytest
from sqlalchemy.engine import make_url

from shared.db.migrate import SQL_DIR


@pytest.mark.db
def test_migration_041_prefers_latest_rule_decisions_and_restores_v17():
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("마이그레이션 시험에는 TEST_DB_MIGRATION_URL이 필요합니다.")

    up = (SQL_DIR / "041_nol_types_rule.sql").read_text()
    down = (SQL_DIR / "041_nol_types_rule_down.sql").read_text()
    dsn = make_url(owner_url).set(drivername="postgresql").render_as_string(hide_password=False)

    with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
        db.execute(down, prepare=False)
        db.execute(down, prepare=False)
        db.execute("""
            INSERT INTO public.festivals (festival_id, title, region_code, category, source_class_level2,
                                          review_status, published_at)
            VALUES ('fst_T41001', '041 시험', 'SEOUL', 'event', 'EV03', 'approved', now())
        """)
        insert = """
            INSERT INTO public.festival_tags (
                festival_id, tag, decision, rule_id, source_checksum, prompt_version, verified_by,
                score, evidence_field, evidence_quote, decided_at
            ) VALUES ('fst_T41001', %s, %s, 'test-041', %s, %s, 'rule', 50, %s, %s, now())
        """
        with db.cursor() as cursor:
            cursor.executemany(insert, [
                ("solo", "recommended", "legacy", "five-types-v1.2", "overview", "기존 인용"),
                ("solo", "recommended", "v17", "five-types-v1.7", "program", "v1.7 인용"),
                ("solo", "recommended", "rule-old", "nol-types-v1", "program", "오래된 인용"),
                ("solo", "recommended", "rule-new", "nol-types-v1", "program", "최신 인용"),
                ("family_relaxed", "recommended", "v17", "five-types-v1.7", "program", "v1.7 가족 인용"),
                ("family_relaxed", "excluded", "rule-new", "nol-types-v1", None, None),
            ])

        def visible():
            db.execute("SET LOCAL ROLE noldaga_app")
            rows = db.execute("""
                SELECT tag, prompt_version, source_checksum, evidence_field FROM public.festival_tags
                WHERE festival_id = 'fst_T41001'
            """).fetchall()
            db.execute("RESET ROLE")
            return set(rows)

        db.execute(up, prepare=False)
        insert_eco = """
            INSERT INTO public.festival_tags (
                festival_id, tag, decision, rule_id, source_checksum, prompt_version, verified_by, score, answers
            ) VALUES (
                'fst_T41001', 'pet', %s, 'test-041', 'rule-eco', 'nol-types-v1', 'rule', 10,
                '{"raw_score": 10, "reasons": ["자연·생태 축제예요"]}'
            )
        """
        with pytest.raises(psycopg.errors.CheckViolation) as error, db.transaction():
            db.execute(insert_eco, ("recommended",))
        assert error.value.diag.constraint_name == "festival_tags_check2"
        db.execute(insert_eco, ("below",))
        assert {row[0] for row in visible()} == {"solo"}

        # eventplace 인용은 첫 up에서 제약을 확장한 다음에 삽입할 수 있다.
        db.execute(insert, ("pet", "recommended", "rule-park", "nol-types-v1", "eventplace", "공원"))
        db.execute(up, prepare=False)
        assert visible() == {
            ("solo", "nol-types-v1", "rule-new", "program"),
            ("pet", "nol-types-v1", "rule-park", "eventplace"),
        }
        db.execute(insert, ("friends_activity", "recommended", "rule-title", "nol-types-v1", "title", "시험"))
        db.execute(insert, ("friends_activity", "recommended", "rule-title", "nol-types-v1", "title", "새 판정"))
        db.execute(down, prepare=False)
        assert visible() == {
            ("solo", "five-types-v1.7", "v17", "program"),
            ("family_relaxed", "five-types-v1.7", "v17", "program"),
        }
        assert db.execute("""
            SELECT count(*) FROM public.festival_tags
            WHERE festival_id = 'fst_T41001' AND prompt_version = 'nol-types-v1'
        """).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute(insert, ("solo", "recommended", "v17", "five-types-v1.7", "program", "중복 인용"))
        db.execute(up, prepare=False)
        assert visible() == {
            ("solo", "five-types-v1.7", "v17", "program"),
            ("family_relaxed", "five-types-v1.7", "v17", "program"),
        }


@pytest.mark.db
@pytest.mark.parametrize("field", ["title", "eventplace"])
@pytest.mark.parametrize("version", ["five-types-v1.7", None])
def test_migration_041_rejects_new_quote_fields_for_legacy_versions(field, version):
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("마이그레이션 시험에는 TEST_DB_MIGRATION_URL이 필요합니다.")
    dsn = make_url(owner_url).set(drivername="postgresql").render_as_string(hide_password=False)
    down = (SQL_DIR / "041_nol_types_rule_down.sql").read_text()

    with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
        db.execute("""
            INSERT INTO public.festivals (festival_id, title, region_code)
            VALUES ('fst_T41002', '인용 칸 시험', 'SEOUL')
        """)
        rejected = False
        try:
            with db.transaction():
                db.execute("""
                    INSERT INTO public.festival_tags (
                        festival_id, tag, decision, rule_id, source_checksum, prompt_version,
                        verified_by, score, evidence_field, evidence_quote
                    ) VALUES ('fst_T41002', 'solo', 'recommended', 'test-041', 'old', %s, 'rule', 50, %s, '인용')
                """, (version, field))
        except psycopg.errors.CheckViolation as error:
            assert error.diag.constraint_name == "festival_tags_evidence_field_check"
            rejected = True
        db.execute(down, prepare=False)
        assert rejected
