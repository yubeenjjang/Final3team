"""공개 축제·공연·행사의 규칙 점수를 계산하고 저장한다."""

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import Connection, text

from api.ingestion.festivals.normalize import TOURAPI_CATEGORIES
from api.jobs.locks import FIVE_TYPES
from shared.db.session import service_db_session

from . import PROMPT_VERSION, RULE_ID
from .classifier import classify
from .lexicon import build_lexicon
from .store import build_rows, save_decisions

_LEXICON_INPUTS = text("""
    SELECT f.title, ARRAY(
        SELECT s.text FROM public.festival_source_texts s WHERE s.festival_id = f.festival_id
    ) AS texts
    FROM public.festivals f
""")

_INPUTS = text("""
    SELECT f.festival_id, f.title, f.start_date, f.end_date, f.source_class_code,
           COALESCE((
             SELECT jsonb_agg(jsonb_build_object('field', s.field, 'text', s.text)
                              ORDER BY s.field, s.source_id)
             FROM public.festival_source_texts s WHERE s.festival_id = f.festival_id
           ), '[]'::jsonb) AS texts,
           CASE WHEN f.latitude IS NOT NULL AND f.longitude IS NOT NULL THEN (
             SELECT round(111000 * sqrt(min(
               power(s.lat::double precision - f.latitude::double precision, 2)
               + power((s.lng::double precision - f.longitude::double precision)
                       * cos(radians(f.latitude::double precision)), 2)
             )))::integer
             FROM public.facilities s WHERE s.category = 'subway_station'
           ) END AS subway_m
    FROM public.festivals f
    WHERE f.review_status = 'approved' AND f.published_at IS NOT NULL
      AND f.event_status <> 'cancelled'
      AND f.source_class_level2 = ANY(CAST(:classes AS text[]))
      AND (CAST(:ids AS text[]) IS NULL OR f.festival_id = ANY(CAST(:ids AS text[])))
    ORDER BY f.festival_id
""")


def run(connection: Connection, festival_ids: list[str] | None, *, dry_run: bool) -> dict:
    lexicon_inputs = connection.execute(_LEXICON_INPUTS).mappings()
    lexicon = build_lexicon([entry["title"], *entry["texts"]] for entry in lexicon_inputs)
    inputs = connection.execute(
        _INPUTS, {"classes": list(TOURAPI_CATEGORIES), "ids": festival_ids},
    ).mappings()
    festivals = []
    blocked = inserted = skipped = 0
    for entry in inputs:
        raw = {key: entry[key] for key in ("festival_id", "title", "start_date", "end_date", "texts")}
        class_code, subway_m = entry["source_class_code"], entry["subway_m"]
        classified = classify(raw, class_code, subway_m, lexicon=lexicon)
        decisions = build_rows(raw, classified, class_code, subway_m)
        blocked += sum(row["decision"] == "excluded" for row in decisions)
        if not dry_run:
            counts = save_decisions(connection, decisions)
            inserted += counts.inserted
            skipped += counts.skipped
        festivals.append({"festival_id": raw["festival_id"], "title": raw["title"],
                          "decisions": decisions})
    return {
        "prompt_version": PROMPT_VERSION, "rule_id": RULE_ID, "dry_run": dry_run,
        "processed": len(festivals), "blocked": blocked, "inserted": inserted, "skipped": skipped,
        "festivals": festivals,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="맞춤 추천 5유형 규칙 점수 계산")
    parser.add_argument("--festival-id", action="extend", nargs="+", help="판정할 공개 축제 ID")
    parser.add_argument("--dry-run", action="store_true", help="판정을 계산하고 DB에는 저장하지 않음")
    parser.add_argument("--out", type=Path, help="결과 JSON 파일")
    args = parser.parse_args(argv)

    with service_db_session() as session:
        if not args.dry_run and not session.scalar(FIVE_TYPES):
            parser.exit(3, "다른 추천 판정 작업이 실행 중입니다. 잠시 뒤 다시 실행하세요.\n")
        result = run(session.connection(), args.festival_id, dry_run=args.dry_run)
    rendered = json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n"
    if args.out is None:
        sys.stdout.write(rendered)
    else:
        args.out.write_text(rendered, encoding="utf-8")
    print("처리 {processed}개, 막힘 {blocked}건, 저장 {inserted}건, 중복 {skipped}건".format(**result),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
