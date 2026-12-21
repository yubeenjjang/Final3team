"""five-types-v1.7 판정 결과를 PostgreSQL에 적용할 SQL로 내보낸다."""

import argparse
import json
import subprocess
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from psycopg import sql
from sqlalchemy import Connection, Text, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from api.ingestion.festivals.normalize import KST
from api.ingestion.festivals.store import FESTIVAL_SOURCES, FESTIVALS, SOURCE_ID as TOURAPI_SOURCE_ID
from api.recommend.five_types.prompt_v17 import PROMPT_VERSION
from api.recommend.five_types.sample_ids import read_ids_file
from api.recommend.five_types.store import FESTIVAL_TAGS, LEGACY_CONFLICT_PREDICATE
from shared.db.session import service_db_session

EXPORT_COLUMNS = tuple(column.name for column in FESTIVAL_TAGS.c if column.name != "tag_id")
# JSONB는 숫자의 정밀도를, 시각은 무한 시각을 보존하도록 PostgreSQL의 텍스트 표현으로 읽는다.
TEXT_COLUMNS = {"answers": "jsonb", "decided_at": "timestamptz", "created_at": "timestamptz"}
# VALUES의 한 열이 전부 NULL인 경우에도 PostgreSQL이 대상 자료형을 알 수 있게 한다.
VALUE_CASTS = {**TEXT_COLUMNS, "score": "integer", "coverage": "integer"}
CONFLICT_COLUMNS = "festival_id, tag, source_checksum, rule_id, prompt_version"
SUMMARY_COLUMNS = (
    "inserted_rows", "inserted_festivals",
    "same_id_rows", "same_id_festivals", "source_match_rows", "source_match_festivals",
    "skipped_existing_rows", "skipped_missing_festivals",
)


def _load_rows(connection: Connection, festival_ids: list[str] | None) -> Sequence[Mapping[str, Any]]:
    connection.exec_driver_sql("SET LOCAL DateStyle TO 'ISO, YMD'")
    connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
    columns = FESTIVAL_TAGS.c
    source = FESTIVAL_SOURCES.c
    source_refs = select(
        source.festival_id,
        func.jsonb_agg(aggregate_order_by(
            func.jsonb_build_object("source_id", source.source_id, "source_item_id", source.source_item_id),
            (source.source_id == TOURAPI_SOURCE_ID).desc(), source.source_id, source.source_item_id,
        )).label("source_refs"),
    ).group_by(source.festival_id).subquery()
    tag_values = [
        cast(columns[name], Text).label(name) if name in TEXT_COLUMNS else columns[name]
        for name in EXPORT_COLUMNS
    ]
    query = (
        select(*tag_values, FESTIVALS.c.title.label("festival_title"), source_refs.c.source_refs)
        .select_from(FESTIVAL_TAGS)
        .join(FESTIVALS, FESTIVALS.c.festival_id == columns.festival_id)
        .outerjoin(source_refs, source_refs.c.festival_id == columns.festival_id)
        .where(columns.prompt_version == PROMPT_VERSION)
        .order_by(columns.tag_id)
    )
    if festival_ids is not None:
        query = query.where(columns.festival_id.in_(festival_ids))
    return connection.execute(query).mappings().all()


def render_export_sql(
    rows: Sequence[Mapping[str, Any]], *, source_commit: str, generated_at: datetime,
) -> str:
    festivals = {row["festival_id"]: row for row in rows}
    parts = [f"""-- {PROMPT_VERSION} 판정 결과
-- 생성 시각 (KST) {generated_at.astimezone(KST).isoformat(timespec="seconds")}
-- 원본 커밋 {source_commit}
-- 내보낸 행 {len(rows)}개, 축제 {len(festivals)}개
-- 037 적용 뒤 실행. RLS와 적용 이력 조회를 위해 관리자(postgres)로 실행.
-- psql -U postgres -d <대상DB> -v ON_ERROR_STOP=1 -f <파일.sql>
-- 팀원 실행 방법: docker exec -i nol-db psql -U postgres -d noldaga -v ON_ERROR_STOP=1 < 파일.sql

BEGIN;
SET LOCAL client_encoding TO 'UTF8';
SET LOCAL standard_conforming_strings TO on;
SET LOCAL DateStyle TO 'ISO, YMD';

DO $$
BEGIN
  IF to_regclass('migration_meta.schema_migrations') IS NULL THEN
    RAISE EXCEPTION '037 마이그레이션 적용 이력이 필요합니다.';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM migration_meta.schema_migrations WHERE version = 37) THEN
    RAISE EXCEPTION '037 마이그레이션을 먼저 적용하세요.';
  END IF;
END;
$$;
"""]
    if rows:
        festival_values = []
        for festival_id, row in festivals.items():
            source_refs = json.dumps(row.get("source_refs") or [], ensure_ascii=False)
            literals = [sql.Literal(value).as_string() for value in (
                festival_id, row.get("festival_title"), source_refs,
            )]
            festival_values.append(f"      ({', '.join(literals)}::jsonb)")

        values = []
        for order, row in enumerate(rows):
            literals = []
            for name in EXPORT_COLUMNS:
                literal = sql.Literal(row[name]).as_string()
                if name in VALUE_CASTS:
                    literal += f"::{VALUE_CASTS[name]}"
                literals.append(literal)
            values.append(f"      ({', '.join(literals)}, {order})")

        columns = ", ".join(EXPORT_COLUMNS)
        tag_columns = ", ".join(name for name in EXPORT_COLUMNS if name != "festival_id")
        # 판정 시각이 같을 때 037의 최신 판정 선택이 삽입 순서를 사용한다.
        # 여러 원본 축제가 같은 대상과 충돌 키를 가리켜도 첫 행만 삽입 후보로 삼는다.
        parts.append(f"""
CREATE TEMP TABLE five_types_export_summary ON COMMIT DROP AS
WITH exported_festivals (festival_id, title, source_refs) AS (VALUES
{",\n".join(festival_values)}
),
matched_festivals AS (
  SELECT exported.*,
    COALESCE(exact.festival_id, by_source.festival_id) AS target_festival_id,
    exact.festival_id IS NOT NULL AS same_id
  FROM exported_festivals AS exported
  LEFT JOIN public.festivals AS exact USING (festival_id)
  LEFT JOIN LATERAL (
    SELECT target.festival_id
    FROM jsonb_array_elements(exported.source_refs) WITH ORDINALITY AS candidate(ref, priority)
    JOIN public.festival_sources AS target
      ON target.source_id = (candidate.ref->>'source_id')
     AND target.source_item_id = (candidate.ref->>'source_item_id')
    WHERE exact.festival_id IS NULL
    ORDER BY candidate.priority
    LIMIT 1
  ) AS by_source ON true
),
matched_rows AS (
  SELECT target_festival_id AS festival_id, {tag_columns}, same_id, export_order
  FROM (VALUES
{",\n".join(values)}
  ) AS incoming ({columns}, export_order)
  JOIN matched_festivals USING (festival_id)
  WHERE target_festival_id IS NOT NULL
),
insert_candidates AS (
  SELECT DISTINCT ON ({CONFLICT_COLUMNS}) *
  FROM matched_rows
  ORDER BY {CONFLICT_COLUMNS}, export_order
),
inserted AS (
  INSERT INTO public.festival_tags ({columns})
  SELECT {columns} FROM insert_candidates ORDER BY export_order
  ON CONFLICT ({CONFLICT_COLUMNS}) WHERE {LEGACY_CONFLICT_PREDICATE} DO NOTHING
  RETURNING {CONFLICT_COLUMNS}
),
insert_counts AS (
  SELECT count(*) AS inserted_rows,
    count(DISTINCT festival_id) AS inserted_festivals,
    count(*) FILTER (WHERE same_id) AS same_id_rows,
    count(DISTINCT festival_id) FILTER (WHERE same_id) AS same_id_festivals,
    count(*) FILTER (WHERE NOT same_id) AS source_match_rows,
    count(DISTINCT festival_id) FILTER (WHERE NOT same_id) AS source_match_festivals
  FROM inserted JOIN insert_candidates USING ({CONFLICT_COLUMNS})
),
missing AS (
  SELECT count(*) AS skipped_missing_festivals,
    jsonb_agg(jsonb_build_object('festival_id', festival_id, 'title', title, 'source_refs', source_refs)
      ORDER BY festival_id) AS missing_festivals
  FROM matched_festivals
  WHERE target_festival_id IS NULL
)
SELECT insert_counts.*,
  (SELECT count(*) FROM matched_rows) - inserted_rows AS skipped_existing_rows,
  missing.*
FROM insert_counts CROSS JOIN missing;

DO $$
DECLARE
  item jsonb;
BEGIN
  FOR item IN SELECT jsonb_array_elements(missing_festivals) FROM pg_temp.five_types_export_summary
  LOOP
    RAISE NOTICE '축제를 찾을 수 없음: % %, 출처 번호 %',
      item->>'festival_id', item->'title', item->'source_refs';
  END LOOP;
END;
$$;

SELECT {", ".join(SUMMARY_COLUMNS)}
FROM pg_temp.five_types_export_summary;
""")
    else:
        parts.append(f'\nSELECT {", ".join(f"0 AS {name}" for name in SUMMARY_COLUMNS)};\n')
    parts.append(f"""
COMMIT;

-- 확인 쿼리 예시. 이번 실행에서 추가된 수는 위 INSERT의 집계로 확인.
-- 기존에 저장된 판정을 포함한 대상 DB의 v1.7 행 수와 축제 수
-- SELECT count(*) AS row_count, count(DISTINCT festival_id) AS festival_count
-- FROM public.festival_tags WHERE prompt_version = '{PROMPT_VERSION}';
""")
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="맞춤 추천 5유형 v1.7 판정 결과 SQL 내보내기")
    parser.add_argument("--out", type=Path, required=True, help="SQL을 저장할 파일 경로")
    parser.add_argument("--festival-ids-file", type=Path, help="한 줄에 축제 ID 하나를 적은 파일")
    args = parser.parse_args(argv)

    festival_ids = None
    if args.festival_ids_file is not None:
        try:
            festival_ids = read_ids_file(args.festival_ids_file)
        except (OSError, UnicodeError) as exc:
            parser.error(f"축제 ID 파일을 읽을 수 없습니다: {exc}")

    try:
        source_commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent,
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        parser.error("원본 커밋을 기록하려면 Git 체크아웃에서 실행하세요.")

    with service_db_session() as session:
        rows = _load_rows(session.connection(), festival_ids)
    rendered = render_export_sql(rows, source_commit=source_commit, generated_at=datetime.now(KST))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.out.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(rendered)
            temporary.close()
            temporary_path.replace(args.out)
        finally:
            temporary_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
