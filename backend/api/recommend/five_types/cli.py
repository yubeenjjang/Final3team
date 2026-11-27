"""맞춤 추천 5유형 분류 CLI.

예시:
  python -m api.recommend.five_types.cli --festival-id fst_xxx --dry-run
  python -m api.recommend.five_types.cli --seoul-sample 30 --repeat 3 --dry-run --out result.json
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, select

from api.ingestion.festivals.normalize import FESTIVAL_CATEGORY, FESTIVAL_CLASS, KST
from api.ingestion.festivals.store import FESTIVALS
from api.recommend.five_types.llm import FiveTypesLLMClient, OpenAIChatLLMClient, resolve_model
from api.recommend.five_types.prompt import PROMPT_VERSION, build_system_prompt, build_user_prompt
from api.recommend.five_types.questions import FIVE_TYPES, RULE_ID
from api.recommend.five_types.score import TypeDecision, evaluate_festival
from api.recommend.five_types.sources import FestivalSourceBundle, load_festival_sources
from api.recommend.five_types.store import save_five_type_decisions
from api.recommend.five_types.verify import verify_answers
from shared.db.session import service_db_session


def classify_bundle(
    bundle: FestivalSourceBundle,
    llm: FiveTypesLLMClient,
) -> dict[str, TypeDecision]:
    """원문 묶음 1개에 대해 LLM 판정 → 인용 검증 → 점수·상태 계산을 수행한다."""
    system_prompt = build_system_prompt()
    user_prompt = build_user_prompt(bundle)
    raw_response = llm.judge(system_prompt=system_prompt, user_prompt=user_prompt)
    verified = verify_answers(raw_response, bundle)
    return evaluate_festival(bundle, verified)


def select_seoul_sample_ids(connection: Connection, limit: int) -> list[str]:
    """공개된 서울 축제(EV01) 중 표본 N개의 festival_id를 고른다."""
    f = FESTIVALS.c
    rows = connection.execute(
        select(f.festival_id)
        .where(
            f.region_code == "SEOUL",
            f.category == FESTIVAL_CATEGORY,
            f.source_class_level2 == FESTIVAL_CLASS,
            f.review_status == "approved",
            f.published_at.is_not(None),
        )
        .order_by(f.start_date.desc().nullslast(), f.festival_id.asc())
        .limit(limit)
    ).scalars().all()
    return list(rows)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="맞춤 추천 5유형(v1.1) 축제 분류 스크립트")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--festival-id", help="분류할 단일 축제 festival_id")
    target.add_argument("--seoul-sample", type=int, help="공개된 서울 축제 표본 개수 N")
    parser.add_argument("--repeat", type=int, default=1, help="반복 실행 횟수(기본 1)")
    parser.add_argument("--dry-run", action="store_true", help="DB에 저장하지 않고 결과 JSON만 출력")
    parser.add_argument("--out", type=Path, help="결과 JSON을 저장할 파일 경로")
    parser.add_argument("--model", help="사용할 LLM 모델(미지정 시 FIVE_TYPES_MODEL 또는 gpt-6.2-sol)")
    return parser


def _run_with_connection(
    connection: Connection,
    *,
    festival_ids: list[str],
    repeat: int,
    dry_run: bool,
    llm: FiveTypesLLMClient,
) -> dict[str, Any]:
    started_at = datetime.now(KST)
    runs: list[dict[str, Any]] = []
    total_inserted = 0
    total_skipped = 0

    for run_index in range(1, repeat + 1):
        festivals_output: list[dict[str, Any]] = []
        for festival_id in festival_ids:
            bundle = load_festival_sources(connection, festival_id)
            if bundle is None:
                festivals_output.append({
                    "festival_id": festival_id,
                    "error": "FESTIVAL_NOT_FOUND",
                })
                continue
            decisions_by_type = classify_bundle(bundle, llm)
            ordered_decisions = [decisions_by_type[tag] for tag in FIVE_TYPES]
            saved_info: dict[str, int] | None = None
            if not dry_run:
                summary = save_five_type_decisions(
                    connection,
                    ordered_decisions,
                    model=llm.model,
                    prompt_version=PROMPT_VERSION,
                )
                total_inserted += summary.inserted
                total_skipped += summary.skipped
                saved_info = {"inserted": summary.inserted, "skipped": summary.skipped}

            festivals_output.append({
                "festival_id": bundle.festival_id,
                "title": bundle.title,
                "source_checksum": bundle.source_checksum,
                "missing_fields": list(bundle.missing_fields),
                "decisions": {
                    tag: decisions_by_type[tag].as_dict() for tag in FIVE_TYPES
                },
                "saved": saved_info,
            })
        runs.append({"run": run_index, "festivals": festivals_output})

    return {
        "rule_id": RULE_ID,
        "prompt_version": PROMPT_VERSION,
        "model": llm.model,
        "dry_run": dry_run,
        "repeat": repeat,
        "started_at": started_at.isoformat(),
        "ended_at": datetime.now(KST).isoformat(),
        "target_count": len(festival_ids),
        "db": None if dry_run else {"inserted": total_inserted, "skipped": total_skipped},
        "runs": runs,
    }


def run_cli(
    argv: list[str] | None = None,
    *,
    llm_client: FiveTypesLLMClient | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat은 1 이상이어야 합니다.")
    if args.seoul_sample is not None and args.seoul_sample < 1:
        parser.error("--seoul-sample은 1 이상이어야 합니다.")

    llm = llm_client or OpenAIChatLLMClient(model=resolve_model(args.model))

    if engine is not None:
        with engine.begin() as connection:
            festival_ids = (
                [args.festival_id]
                if args.festival_id
                else select_seoul_sample_ids(connection, args.seoul_sample)
            )
            result = _run_with_connection(
                connection,
                festival_ids=festival_ids,
                repeat=args.repeat,
                dry_run=args.dry_run,
                llm=llm,
            )
    else:
        with service_db_session() as session:
            connection = session.connection()
            festival_ids = (
                [args.festival_id]
                if args.festival_id
                else select_seoul_sample_ids(connection, args.seoul_sample)
            )
            result = _run_with_connection(
                connection,
                festival_ids=festival_ids,
                repeat=args.repeat,
                dry_run=args.dry_run,
                llm=llm,
            )

    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return result


def main(argv: list[str] | None = None) -> int:
    run_cli(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
