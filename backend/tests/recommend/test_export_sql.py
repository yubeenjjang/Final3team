import os
from datetime import datetime, timezone

import psycopg
import pytest
from sqlalchemy import make_url

from api.recommend.five_types.export_sql import EXPORT_COLUMNS, main, render_export_sql

_CREATED_AT = datetime(2026, 12, 16, 13, 0, tzinfo=timezone.utc)
_COMMIT = "edcda31a922ed0b8c8620a11ad8921de360edebf"
_QUOTE = "아이의 '첫 축제'\n겨울 🎆 \\"
_ANSWERS = r'{"Q1": {"quote": "아이의 \"첫 축제\"\n🎆", "decimal": 0.12345678901234567890123456789}}'


def test_render_export_sql_uses_safe_literals_and_conflict_key():
    row = dict.fromkeys(EXPORT_COLUMNS)
    row.update(
        festival_id="fst_Export01", tag="solo", status="candidate", decision="pending",
        pending_reason="insufficient_core_evidence", answers=_ANSWERS, rule_id="v1.7",
        evidence_field="overview", evidence_quote=_QUOTE, source_checksum="fixture",
        verified_by="llm", model="fixture", prompt_version="five-types-v1.7",
        decided_at="2026-12-16 13:00:00+00", created_at="2026-12-16 13:00:00+00",
    )
    rendered = render_export_sql([row], source_commit=_COMMIT, generated_at=_CREATED_AT)

    assert "-- 생성 시각 (KST) 2026-12-16T22:00:00+09:00" in rendered
    assert f"-- 원본 커밋 {_COMMIT}" in rendered
    assert "-- 내보낸 행 1개, 축제 1개" in rendered
    assert "037 적용 뒤 실행" in rendered
    assert "-v ON_ERROR_STOP=1 -f" in rendered
    assert rendered.index("BEGIN;") < rendered.index("WHERE version = 37") < rendered.index("INSERT INTO")
    assert rendered.index("INSERT INTO") < rendered.index("COMMIT;")
    assert "tag_id" not in rendered
    assert "NULL::integer, NULL::integer" in rendered
    assert "''첫 축제''\n겨울 🎆 \\\\" in rendered
    assert "::jsonb" in rendered
    assert "WHERE festival_id = incoming.festival_id" in rendered
    assert "ON CONFLICT (festival_id, tag, source_checksum, rule_id, prompt_version) DO NOTHING" in rendered
    assert "SELECT count(*) AS inserted_rows, count(DISTINCT festival_id)" in rendered
    assert "-- FROM public.festival_tags WHERE prompt_version = 'five-types-v1.7';" in rendered


def test_render_empty_export_guards_migrations_without_inserting():
    rendered = render_export_sql([], source_commit=_COMMIT, generated_at=_CREATED_AT)

    assert "-- 내보낸 행 0개, 축제 0개" in rendered
    assert "WHERE version = 37" in rendered
    assert "INSERT INTO" not in rendered
    assert "COMMIT;" in rendered


@pytest.mark.db
def test_export_cli_round_trips_only_v17_and_skips_missing_festivals(db_engine, tmp_path):
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("복원은 TEST_DB_MIGRATION_URL의 관리자 계정이 필요합니다.")
    dsn = make_url(owner_url).set(drivername="postgresql").render_as_string(hide_password=False)
    present, absent, unselected = "fst_Export01", "fst_Export02", "fst_Export03"
    ids_file = tmp_path / "festival-ids.txt"
    ids_file.write_text(f"# 복원할 표본\n{present}\n{absent} # 누락 시험\n{present}\n", encoding="utf-8")
    out = tmp_path / "judgments.sql"
    read_present_rows = """
        SELECT (to_jsonb(t) - 'tag_id')::text FROM public.festival_tags t
        WHERE festival_id = %s AND prompt_version = 'five-types-v1.7'
        ORDER BY tag_id
    """

    with psycopg.connect(dsn, autocommit=True) as db:
        try:
            with db.transaction():
                for festival_id in (present, absent, unselected):
                    db.execute(
                        "INSERT INTO public.festivals (festival_id, title, region_code) VALUES (%s, '시험', 'SEOUL')",
                        (festival_id,),
                    )
                for festival_id, version, checksum, score in (
                    (present, "five-types-v1.7", "z-first", None),
                    (present, "five-types-v1.7", "a-second", None),
                    (absent, "five-types-v1.7", "absent", None),
                    (unselected, "five-types-v1.7", "unselected", None),
                    (present, "five-types-v1.2", "old", 70),
                ):
                    db.execute("""
                        INSERT INTO public.festival_tags (
                            festival_id, tag, decision, score, coverage, rule_id, evidence_field,
                            evidence_quote, source_checksum, verified_by, model, prompt_version,
                            decided_at, created_at, answers
                        ) VALUES (
                            %s, 'solo', 'recommended', %s, %s, 'fixture', 'overview',
                            %s, %s, 'llm', 'fixture', %s,
                            '2026-12-16 13:00:00.123456+00', 'infinity', %s::jsonb
                        )
                    """, (festival_id, score, score, _QUOTE, checksum, version, _ANSWERS))

            expected = db.execute(read_present_rows, (present,)).fetchall()
            assert main(["--out", str(out)]) == 0
            assert "-- 내보낸 행 4개, 축제 3개" in out.read_text(encoding="utf-8")
            assert main(["--out", str(out), "--festival-ids-file", str(ids_file)]) == 0
            rendered = out.read_text(encoding="utf-8")
            assert "-- 내보낸 행 3개, 축제 2개" in rendered
            assert unselected not in rendered and "five-types-v1.2" not in rendered
            ids_file.write_text("# 빈 목록\n", encoding="utf-8")
            assert main(["--out", str(out), "--festival-ids-file", str(ids_file)]) == 0
            assert "-- 내보낸 행 0개, 축제 0개" in out.read_text(encoding="utf-8")

            db.execute(
                "DELETE FROM public.festival_tags WHERE festival_id = ANY(%s)", ([present, absent, unselected],),
            )
            db.execute("DELETE FROM public.festivals WHERE festival_id = %s", (absent,))
            for inserted_rows, inserted_festivals in [(2, 1), (0, 0)]:
                cursor = db.execute(rendered, prepare=False)
                while cursor.description is None and cursor.nextset():
                    pass
                assert cursor.fetchone() == (inserted_rows, inserted_festivals)
                assert db.execute(
                    "SELECT count(*) FROM public.festival_tags WHERE festival_id = ANY(%s)",
                    ([present, absent, unselected],),
                ).fetchone() == (2,)
                assert db.execute(read_present_rows, (present,)).fetchall() == expected
        finally:
            db.execute(
                "DELETE FROM public.festival_tags WHERE festival_id = ANY(%s)", ([present, absent, unselected],),
            )
            db.execute(
                "DELETE FROM public.festivals WHERE festival_id = ANY(%s)", ([present, absent, unselected],),
            )
