import argparse
import json
import os
import sys
from dataclasses import replace
from datetime import datetime

import httpx2
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from api.ingestion.festivals.normalize import KST
from api.ingestion.festivals.store import ErrorEntry, JobResult
from api.ingestion.seoul_culture import client as seoul_client
from api.ingestion.seoul_culture.client import SERVICE, SeoulCultureError, fetch_events
from api.ingestion.seoul_culture.normalize import SeoulFestival, normalize_event
from api.ingestion.seoul_culture.store import SeoulCultureJobResult, SeoulCultureStore
from api.jobs import locks
from shared.db.session import service_db_session


def enabled() -> bool:
    return os.environ.get("SEOUL_CULTURE_ENABLED", "false").strip().lower() == "true"


def _error(code: str, content_id: str | None = None) -> ErrorEntry:
    return {"content_id": content_id, "stage": SERVICE, "code": code}


def _fetch_rows(http_client: httpx2.Client | None, stats: dict[str, int]) -> list[dict]:
    if fetch_events is seoul_client.fetch_events:
        return fetch_events(http_client, stats=stats)
    return fetch_events(http_client)


def _prepare_events(rows: list[dict], started_at: datetime) -> tuple[list[SeoulFestival], list[ErrorEntry]]:
    events = []
    errors = []
    for row in rows:
        event, content_id, code = normalize_event(row, started_at.date())
        if code:
            errors.append(_error(code, content_id))
        if event is not None:
            events.append(event)

    # 한 목록 안에 같은 번호로 서로 다른 축제 정보가 오면 어느 쪽도 채택하지 않는다.
    versions: dict[str, set[str]] = {}
    for event in events:
        versions.setdefault(event.source_item_id, set()).add(event.raw_checksum)
    conflicting_ids = {item_id for item_id, checksums in versions.items() if len(checksums) > 1}
    errors.extend(_error("CONFLICTING_SOURCE_ID", item_id) for item_id in sorted(conflicting_ids))
    unique = {event.source_item_id: event for event in events if event.source_item_id not in conflicting_ids}
    # 같은 원본의 반복 노출은 정상 행으로 한 번만 처리하고 나머지는 제외 건수에 포함한다.
    return list(unique.values()), errors


def collect_to_db(
    started_at: datetime,
    *,
    locked_engine: Engine,
    http_client: httpx2.Client | None = None,
    link_only: bool = False,
    dry_run: bool = False,
) -> JobResult:
    """정기 실행기 또는 수동 실행기가 축제 수집 잠금을 보유한 상태에서 서울시 축제를 보강한다."""
    if dry_run and not link_only:
        raise ValueError("dry_run은 link_only=True일 때만 사용할 수 있습니다.")

    store = SeoulCultureStore(locked_engine)
    if dry_run:
        fetch_stats: dict[str, int] = {}
        try:
            rows = _fetch_rows(http_client, fetch_stats)
        except SeoulCultureError:
            raise RuntimeError("서울시 문화행사 목록 수집에 실패했습니다.") from None
        unique_events, errors = _prepare_events(rows, started_at)
        try:
            result = store.simulate_link_only(started_at, unique_events, len(rows), errors)
        except SQLAlchemyError:
            raise RuntimeError("서울시 문화행사 DB 저장에 실패했습니다.") from None
        return replace(result, api_pages=fetch_stats.get("pages", 0))

    job_id = store.start_job(started_at)
    fetch_stats = {}
    try:
        rows = _fetch_rows(http_client, fetch_stats) if link_only else fetch_events(http_client)
    except SeoulCultureError as error:
        if link_only:
            store.finish_job(job_id, [], 0, [_error(error.code)], failed=True, link_only=True)
        else:
            store.finish_job(job_id, [], 0, [_error(error.code)], failed=True)
        raise RuntimeError("서울시 문화행사 목록 수집에 실패했습니다.") from None

    unique_events, errors = _prepare_events(rows, started_at)
    try:
        if link_only:
            result = store.finish_job(job_id, unique_events, len(rows), errors, link_only=True)
            if isinstance(result, SeoulCultureJobResult):
                return replace(result, api_pages=fetch_stats.get("pages", 0))
            return result
        return store.finish_job(job_id, unique_events, len(rows), errors)
    except SQLAlchemyError:
        if link_only:
            store.finish_job(job_id, [], len(rows), [*errors, _error("DB_ERROR")], failed=True, link_only=True)
        else:
            store.finish_job(job_id, [], len(rows), [*errors, _error("DB_ERROR")], failed=True)
        raise RuntimeError("서울시 문화행사 DB 저장에 실패했습니다.") from None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="서울시 문화행사 중 기존 TourAPI 축제와 연결되는 행사만 1회 보강합니다.",
    )
    parser.add_argument(
        "--link-only",
        action="store_true",
        help="기존 TourAPI 축제에 연결되는 행사만 반영하고, 미연결 행사는 격리하지 않습니다(필수).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="실제 연결과 동일하게 처리하되 마지막에 트랜잭션을 롤백하고 연결 예정 목록과 요약만 출력합니다.",
    )
    return parser


def main(argv: list[str] | None = None, *, http_client: httpx2.Client | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.link_only:
        parser.error("이 수동 명령은 1회용 연결 전용입니다. --link-only 옵션을 지정해 주세요.")

    started_at = datetime.now(KST)
    try:
        with service_db_session() as lock:
            if not lock.scalar(locks.FESTIVALS):
                print("축제 수집 잠금을 획득하지 못했습니다. 다른 축제 수집 작업이 실행 중입니다.", file=sys.stderr)
                return 3
            if not os.environ.get("SEOUL_OPEN_API_KEY", "").strip():
                print("SEOUL_OPEN_API_KEY 환경변수가 필요합니다.", file=sys.stderr)
                return 1
            result = collect_to_db(
                started_at,
                locked_engine=lock.get_bind(),
                http_client=http_client,
                link_only=True,
                dry_run=args.dry_run,
            )
    except ValueError:
        print("공통 DB 접속 설정을 확인해 주세요.", file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("서울시 문화행사 DB 작업에 실패했습니다. DB 설정과 연결을 확인해 주세요.", file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1

    linked_items = result.linked_items if isinstance(result, SeoulCultureJobResult) else ()
    linked = result.linked if isinstance(result, SeoulCultureJobResult) else 0
    already_linked = result.already_linked if isinstance(result, SeoulCultureJobResult) else 0
    skipped_unlinked = result.skipped_unlinked if isinstance(result, SeoulCultureJobResult) else 0
    api_pages = result.api_pages if isinstance(result, SeoulCultureJobResult) else 0

    if args.dry_run:
        print(f"[dry-run] 연결 예정 축제: {linked}건")
        for item in linked_items:
            print(f"- {item.festival_id} | {item.title} | seoul:{item.source_item_id}")

    summary = {
        "link_only": True,
        "dry_run": args.dry_run,
        "job_id": None if args.dry_run else result.job_id,
        "status": result.status,
        "scanned": result.scanned,
        "linked": linked,
        "already_linked": already_linked,
        "skipped_unlinked": skipped_unlinked,
        "rejected": result.rejected,
        "api_pages": api_pages,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if result.status == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
