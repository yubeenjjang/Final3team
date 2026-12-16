"""five-types-v1.7 판정 결과를 PostgreSQL에 적용할 SQL로 내보낸다."""

import argparse
import subprocess
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from psycopg import sql
from sqlalchemy import Connection, Text, cast, select

from api.ingestion.festivals.normalize import KST
from api.recommend.five_types.prompt_v17 import PROMPT_VERSION
from api.recommend.five_types.sample_ids import read_ids_file
from api.recommend.five_types.store import FESTIVAL_TAGS
from shared.db.session import service_db_session

EXPORT_COLUMNS = tuple(column.name for column in FESTIVAL_TAGS.c if column.name != "tag_id")
# JSONB는 숫자의 정밀도를, 시각은 무한 시각을 보존하도록 PostgreSQL의 텍스트 표현으로 읽는다.
TEXT_COLUMNS = {"answers": "jsonb", "decided_at": "timestamptz", "created_at": "timestamptz"}
# VALUES의 한 열이 전부 NULL인 경우에도 PostgreSQL이 대상 자료형을 알 수 있게 한다.
VALUE_CASTS = {**TEXT_COLUMNS, "score": "integer", "coverage": "integer"}


def _load_rows(connection: Connection, festival_ids: list[str] | None) -> Sequence[Mapping[str, Any]]:
    connection.exec_driver_sql("SET LOCAL DateStyle TO 'ISO, YMD'")
    connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
    columns = FESTIVAL_TAGS.c
    query = select(*(
        cast(columns[name], Text).label(name) if name in TEXT_COLUMNS else columns[name]
        for name in EXPORT_COLUMNS
    )).where(columns.prompt_version == PROMPT_VERSION).order_by(columns.tag_id)
    if festival_ids is not None:
        query = query.where(columns.festival_id.in_(festival_ids))
    return connection.execute(query).mappings().all()


def render_export_sql(
    rows: Sequence[Mapping[str, Any]], *, source_commit: str, generated_at: datetime,
) -> str:
    festival_count = len({row["festival_id"] for row in rows})
    parts = [f"""-- {PROMPT_VERSION} 판정 결과
-- 생성 시각 (KST) {generated_at.astimezone(KST).isoformat(timespec="seconds")}
-- 원본 커밋 {source_commit}
-- 내보낸 행 {len(rows)}개, 축제 {festival_count}개
-- 037 적용 뒤 실행. RLS와 적용 이력 조회를 위해 관리자(postgres)로 실행.
-- psql -U postgres -d <대상DB> -v ON_ERROR_STOP=1 -f <파일.sql>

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
        # 판정 시각이 같을 때 037의 최신 판정 선택이 삽입 순서를 사용한다.
        parts.append(f"""
WITH inserted AS (
  INSERT INTO public.festival_tags ({columns})
  SELECT {columns}
  FROM (VALUES
{",\n".join(values)}
  ) AS incoming ({columns}, export_order)
  WHERE EXISTS (
    SELECT 1 FROM public.festivals WHERE festival_id = incoming.festival_id
  )
  ORDER BY incoming.export_order
  ON CONFLICT (festival_id, tag, source_checksum, rule_id, prompt_version) DO NOTHING
  RETURNING festival_id
)
SELECT count(*) AS inserted_rows, count(DISTINCT festival_id) AS inserted_festivals
FROM inserted;
""")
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
