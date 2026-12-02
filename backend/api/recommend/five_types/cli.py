"""맞춤 추천 5유형 분류 CLI.

예시:
  python -m api.recommend.five_types.cli --festival-id fst_xxx --dry-run
  python -m api.recommend.five_types.cli --seoul-sample 30 --repeat 3 --dry-run --out result.json
  python -m api.recommend.five_types.cli --public --live-only --classes EV02,EV03 --dry-run --max-calls 50

대상은 공개된 축제·공연·행사(EV01·EV02·EV03, 2026-12-01 범위 확대)다.
"""

import argparse
import json
import sys
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from sqlalchemy import Connection, Engine, Select, select

from api.ingestion.festivals.normalize import KST, TOURAPI_CATEGORIES
from api.ingestion.festivals.store import FESTIVALS
from api.recommend.five_types.llm import FiveTypesLLMClient, LLMError, OpenAIChatLLMClient, resolve_model
from api.recommend.five_types.prompt import PROMPT_VERSION, build_system_prompt, build_user_prompt
from api.recommend.five_types.questions import FIVE_TYPES, RULE_ID
from api.recommend.five_types.run_records import RunRecorder
from api.recommend.five_types.sample_ids import read_ids_file
from api.recommend.five_types.score import TypeDecision, evaluate_festival
from api.recommend.five_types.sources import FestivalSourceBundle, load_festival_sources
from api.recommend.five_types.store import save_five_type_decisions
from api.recommend.five_types.verify import VerifiedAnswer, verify_answers
from shared.db.session import service_db_session


def classify_bundle(
    bundle: FestivalSourceBundle,
    llm: FiveTypesLLMClient,
) -> dict[str, TypeDecision]:
    """원문 묶음 1개에 대해 LLM 판정 → 인용 검증 → 점수·상태 계산을 수행한다."""
    return _classify_bundle(bundle, llm)[2]


def _classify_bundle(
    bundle: FestivalSourceBundle,
    llm: FiveTypesLLMClient,
) -> tuple[dict[str, Any], dict[str, VerifiedAnswer], dict[str, TypeDecision], float]:
    system_prompt = build_system_prompt()
    user_prompt = build_user_prompt(bundle)
    started = perf_counter()
    raw_response = llm.judge(system_prompt=system_prompt, user_prompt=user_prompt)
    elapsed_ms = round((perf_counter() - started) * 1000, 3)
    verified = verify_answers(raw_response, bundle)
    return raw_response, verified, evaluate_festival(bundle, verified), elapsed_ms


def public_ids_query(
    *,
    classes: tuple[str, ...] = tuple(TOURAPI_CATEGORIES),
    seoul_only: bool = False,
    live_on: date | None = None,
    limit: int | None = None,
) -> Select:
    """공개된 축제·공연·행사의 festival_id 조회문. live_on을 주면 그날 이후에 끝나는 것만 고른다."""
    unknown = set(classes) - set(TOURAPI_CATEGORIES)
    if unknown:
        raise ValueError(f"알 수 없는 분류 코드: {sorted(unknown)}")
    f = FESTIVALS.c
    conditions = [
        f.source_class_level2.in_(classes),
        f.review_status == "approved",
        f.published_at.is_not(None),
    ]
    if seoul_only:
        conditions.append(f.region_code == "SEOUL")
    if live_on is not None:
        conditions.append(f.end_date >= live_on)
    query = select(f.festival_id).where(*conditions).order_by(
        f.start_date.desc().nullslast(), f.festival_id.asc(),
    )
    return query.limit(limit) if limit is not None else query


def select_seoul_sample_ids(connection: Connection, limit: int) -> list[str]:
    """공개된 서울 축제·공연·행사 중 표본 N개의 festival_id를 고른다."""
    return list(connection.execute(public_ids_query(seoul_only=True, limit=limit)).scalars().all())


def select_public_ids(
    connection: Connection, *, classes: tuple[str, ...], live_on: date | None,
) -> list[str]:
    """공개된 축제·공연·행사 전체(또는 안 끝난 것)의 festival_id를 고른다."""
    return list(connection.execute(public_ids_query(classes=classes, live_on=live_on)).scalars().all())


def _parse_classes(text: str) -> tuple[str, ...]:
    classes = tuple(dict.fromkeys(part.strip().upper() for part in text.split(",") if part.strip()))
    unknown = set(classes) - set(TOURAPI_CATEGORIES)
    if not classes or unknown:
        raise argparse.ArgumentTypeError(f"분류는 {', '.join(TOURAPI_CATEGORIES)} 중에서 쉼표로 적어 주세요.")
    return classes


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="맞춤 추천 5유형 축제·공연·행사 분류 스크립트")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--festival-id", help="분류할 단일 축제 festival_id")
    target.add_argument("--seoul-sample", type=int, help="공개된 서울 축제·공연·행사 표본 개수 N")
    target.add_argument("--public", action="store_true", help="공개된 축제·공연·행사 전체")
    target.add_argument("--ids-file", type=Path, help="한 줄에 축제 ID 하나를 적은 표본 파일")
    parser.add_argument(
        "--classes", type=_parse_classes, default=tuple(TOURAPI_CATEGORIES),
        help="--public 대상 분류(쉼표 구분, 기본 EV01,EV02,EV03)",
    )
    parser.add_argument("--live-only", action="store_true", help="--public에서 오늘(KST) 이후에 끝나는 것만")
    parser.add_argument("--repeat", type=int, default=1, help="반복 실행 횟수(기본 1)")
    parser.add_argument("--max-calls", type=int, help="반복을 포함한 LLM 호출 상한")
    parser.add_argument("--run-dir", type=Path, help="호출별 기록을 저장할 새 디렉터리 또는 빈 디렉터리")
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
    skip_empty_sources: bool = False,
    max_calls: int | None = None,
    recorder: RunRecorder | None = None,
) -> dict[str, Any]:
    started_at = datetime.now(KST)
    runs: list[dict[str, Any]] = []
    total_inserted = 0
    total_skipped = 0
    calls = 0

    for run_index in range(1, repeat + 1):
        festivals_output: list[dict[str, Any]] = []
        for festival_id in festival_ids:
            if calls == max_calls:
                break
            bundle = load_festival_sources(connection, festival_id)
            if bundle is None or (skip_empty_sources and not bundle.items):
                reason = "FESTIVAL_NOT_FOUND" if bundle is None else "NO_SOURCE_TEXT"
                festivals_output.append({"festival_id": festival_id, "error": reason})
                if recorder is not None:
                    recorder.skip(festival_id, reason)
                continue
            calls += 1
            started = perf_counter()
            try:
                raw, verified, decisions_by_type, elapsed_ms = _classify_bundle(bundle, llm)
            except LLMError as exc:
                if recorder is None:
                    raise
                recorder.record(bundle, run_index, round((perf_counter() - started) * 1000, 3), error=exc)
                festivals_output.append({"festival_id": festival_id, "error": "LLM_ERROR"})
                continue
            decisions = {tag: decisions_by_type[tag].as_dict() for tag in FIVE_TYPES}
            if recorder is not None:
                recorder.record(bundle, run_index, elapsed_ms, response=raw, verified=verified, decisions=decisions)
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
                "decisions": decisions,
                "saved": saved_info,
            })
        runs.append({"run": run_index, "festivals": festivals_output})
        if calls == max_calls:
            break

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
    if args.max_calls is not None and args.max_calls < 0:
        parser.error("--max-calls는 0 이상이어야 합니다.")
    if not args.public and (args.live_only or args.classes != tuple(TOURAPI_CATEGORIES)):
        parser.error("--classes·--live-only는 --public과 함께 씁니다.")

    selected_ids = None
    if args.ids_file is not None:
        try:
            selected_ids = read_ids_file(args.ids_file)
        except (OSError, UnicodeError) as exc:
            parser.error(f"표본 ID 파일을 읽을 수 없습니다: {exc}")
    elif args.festival_id is not None:
        selected_ids = [args.festival_id]

    def check_call_limit(festival_ids: list[str]) -> None:
        planned_calls = len(festival_ids) * args.repeat
        if args.max_calls is not None and planned_calls > args.max_calls:
            parser.error(
                f"예정 호출 {planned_calls}회가 --max-calls {args.max_calls}회를 초과합니다."
            )

    if selected_ids is not None:
        check_call_limit(selected_ids)

    def run(connection: Connection) -> dict[str, Any]:
        festival_ids = selected_ids
        if festival_ids is None:
            if args.public:
                live_on = datetime.now(KST).date() if args.live_only else None
                festival_ids = select_public_ids(connection, classes=args.classes, live_on=live_on)
            else:
                festival_ids = select_seoul_sample_ids(connection, args.seoul_sample)
            check_call_limit(festival_ids)
        llm = llm_client or OpenAIChatLLMClient(model=resolve_model(args.model))
        recording = (
            RunRecorder(args.run_dir, festival_ids=festival_ids, repeat=args.repeat, model=llm.model)
            if args.run_dir is not None else nullcontext()
        )
        with recording as recorder:
            return _run_with_connection(
                connection,
                festival_ids=festival_ids,
                repeat=args.repeat,
                dry_run=args.dry_run,
                llm=llm,
                skip_empty_sources=args.ids_file is not None or args.public,
                max_calls=args.max_calls,
                recorder=recorder,
            )

    if engine is not None:
        with engine.begin() as connection:
            result = run(connection)
    else:
        with service_db_session() as session:
            result = run(session.connection())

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
