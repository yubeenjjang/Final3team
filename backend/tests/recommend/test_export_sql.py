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
    assert (
        "-- 팀원 실행 방법: docker exec -i nol-db psql -U postgres -d noldaga -v ON_ERROR_STOP=1 < 파일.sql"
        in rendered
    )
    assert rendered.index("BEGIN;") < rendered.index("WHERE version = 37") < rendered.index("INSERT INTO")
    assert rendered.index("INSERT INTO") < rendered.index("COMMIT;")
    assert "tag_id" not in rendered
    assert "NULL::integer, NULL::integer" in rendered
    assert "''첫 축제''\n겨울 🎆 \\\\" in rendered
    assert "::jsonb" in rendered
    assert "COALESCE(exact.festival_id, by_source.festival_id)" in rendered
    assert (
        "ON CONFLICT (festival_id, tag, source_checksum, rule_id, prompt_version) "
        "WHERE prompt_version IS DISTINCT FROM 'nol-types-v1' DO NOTHING"
    ) in rendered
    assert "skipped_existing_rows, skipped_missing_festivals" in rendered
    assert "-- FROM public.festival_tags WHERE prompt_version = 'five-types-v1.7';" in rendered


def test_render_empty_export_guards_migrations_without_inserting():
    rendered = render_export_sql([], source_commit=_COMMIT, generated_at=_CREATED_AT)

    assert "-- 내보낸 행 0개, 축제 0개" in rendered
    assert "WHERE version = 37" in rendered
    assert "INSERT INTO" not in rendered
    assert "0 AS skipped_existing_rows, 0 AS skipped_missing_festivals" in rendered
    assert "COMMIT;" in rendered


@pytest.mark.db
def test_export_cli_restores_v17_by_id_and_sources_without_changing_existing_rows(db_engine, tmp_path):
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("복원은 TEST_DB_MIGRATION_URL의 관리자 계정이 필요합니다.")
    dsn = make_url(owner_url).set(drivername="postgresql").render_as_string(hide_password=False)
    present, moved, fallback, missing, unselected = (f"fst_Export0{i}" for i in range(1, 6))
    moved_target, other_target = "fst_Export06", "fst_Export07"
    secondary_source = "a_export_fixture"
    missing_ref = "export-'missing'"
    source_festivals = [present, moved, fallback, missing, unselected]
    target_festivals = [present, moved_target, other_target]
    ids_file = tmp_path / "festival-ids.txt"
    ids_file.write_text(
        f"# 복원할 표본\n{present}\n{moved}\n{fallback}\n{missing} # 누락 시험\n{present}\n",
        encoding="utf-8",
    )
    out = tmp_path / "judgments.sql"
    read_v17 = """
        SELECT (to_jsonb(t) - 'tag_id' || jsonb_build_object('festival_id', %s::text))::text
        FROM public.festival_tags t
        WHERE festival_id = %s AND prompt_version = 'five-types-v1.7'
        ORDER BY tag_id
    """
    read_old = """
        SELECT to_jsonb(t)::text FROM public.festival_tags t
        WHERE festival_id = %s AND prompt_version = 'five-types-v1.2'
    """
    insert_source = """
        INSERT INTO public.festival_sources (festival_id, source_id, source_item_id, raw_checksum, fetched_at)
        VALUES (%s, %s, %s, 'fixture', now())
    """

    with psycopg.connect(dsn, autocommit=True) as db:
        try:
            with db.transaction():
                for festival_id in [*source_festivals, moved_target, other_target]:
                    db.execute(
                        "INSERT INTO public.festivals (festival_id, title, region_code) VALUES (%s, %s, 'SEOUL')",
                        (festival_id, _QUOTE if festival_id == missing else "시험"),
                    )
                for source_id in ("tourapi", secondary_source):
                    db.execute("""
                        INSERT INTO public.data_sources (source_id, name, scope, is_realtime)
                        VALUES (%s, '시험', 'national', false)
                        ON CONFLICT (source_id) DO NOTHING
                    """, (source_id,))
                for source in (
                    (present, "tourapi", "export-present"),
                    (moved, secondary_source, "export-moved"),
                    (moved, "tourapi", "export-moved"),
                    (fallback, "tourapi", "export-no-match"),
                    (fallback, secondary_source, "export-fallback"),
                    (missing, "tourapi", missing_ref),
                ):
                    db.execute(insert_source, source)
                for festival_id, version, checksum, score in (
                    (present, "five-types-v1.7", "z-first", None),
                    (present, "five-types-v1.7", "a-second", None),
                    (moved, "five-types-v1.7", "moved", None),
                    (fallback, "five-types-v1.7", "z-first", None),
                    (fallback, "five-types-v1.7", "fallback", None),
                    (missing, "five-types-v1.7", "missing-one", None),
                    (missing, "five-types-v1.7", "missing-two", None),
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

            expected_present = db.execute(read_v17, (present, present)).fetchall()
            # 출처로 연결된 축제의 첫 판정은 같은 대상의 z-first 판정과 충돌한다.
            expected_fallback = db.execute(read_v17, (present, fallback)).fetchall()[1:]
            expected_moved = db.execute(read_v17, (moved_target, moved)).fetchall()
            expected_old = db.execute(read_old, (present,)).fetchall()
            assert main(["--out", str(out)]) == 0
            assert "-- 내보낸 행 8개, 축제 5개" in out.read_text(encoding="utf-8")
            assert main(["--out", str(out), "--festival-ids-file", str(ids_file)]) == 0
            rendered = out.read_text(encoding="utf-8")
            assert "-- 내보낸 행 7개, 축제 4개" in rendered
            assert unselected not in rendered and "five-types-v1.2" not in rendered
            ids_file.write_text("# 빈 목록\n", encoding="utf-8")
            assert main(["--out", str(out), "--festival-ids-file", str(ids_file)]) == 0
            assert "-- 내보낸 행 0개, 축제 0개" in out.read_text(encoding="utf-8")

            source_only = [moved, fallback, missing]
            with db.transaction():
                db.execute("""
                    DELETE FROM public.festival_tags
                    WHERE festival_id = ANY(%s) AND prompt_version = 'five-types-v1.7'
                """, ([present, *source_only],))
                db.execute(
                    "DELETE FROM public.festival_sources WHERE festival_id = ANY(%s)", (source_festivals,),
                )
                db.execute("DELETE FROM public.festivals WHERE festival_id = ANY(%s)", (source_only,))
                for source in (
                    (other_target, "tourapi", "export-present"),
                    (other_target, secondary_source, "export-moved"),
                    (moved_target, "tourapi", "export-moved"),
                    (present, secondary_source, "export-fallback"),
                ):
                    db.execute(insert_source, source)

            notices = []
            db.add_notice_handler(lambda notice: notices.append(notice.message_primary))
            for expected_counts in ((4, 2, 2, 1, 2, 2, 1, 1), (0, 0, 0, 0, 0, 0, 5, 1)):
                notices.clear()
                cursor = db.execute(rendered, prepare=False)
                while cursor.description is None and cursor.nextset():
                    pass
                assert [column.name for column in cursor.description] == [
                    "inserted_rows", "inserted_festivals", "same_id_rows", "same_id_festivals",
                    "source_match_rows", "source_match_festivals", "skipped_existing_rows",
                    "skipped_missing_festivals",
                ]
                assert cursor.fetchone() == expected_counts
                missing_notice, = notices
                assert all(value in missing_notice for value in (missing, "첫 축제", "tourapi", missing_ref))
                assert db.execute(
                    "SELECT count(*) FROM public.festival_tags WHERE prompt_version = 'five-types-v1.7'",
                ).fetchone() == (5,)  # 복원 4행과 내보내지 않은 기존 1행
                assert db.execute(read_v17, (present, present)).fetchall() == expected_present + expected_fallback
                assert db.execute(read_v17, (moved_target, moved_target)).fetchall() == expected_moved
                assert db.execute(read_v17, (other_target, other_target)).fetchall() == []
                assert db.execute(read_old, (present,)).fetchall() == expected_old
        finally:
            with db.transaction():
                festival_ids = list(set(source_festivals + target_festivals))
                for table in ("festival_tags", "festival_sources", "festivals"):
                    db.execute(f"DELETE FROM public.{table} WHERE festival_id = ANY(%s)", (festival_ids,))
                db.execute("DELETE FROM public.data_sources WHERE source_id = %s", (secondary_source,))
