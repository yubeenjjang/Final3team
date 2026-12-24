"""대한민국 구석구석 축제 좋아요 수를 한 회차 수집한다."""

import json
from dataclasses import asdict
from datetime import datetime

import httpx2
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from api.ingestion.festivals.normalize import KST
from api.ingestion.visitkorea_likes import store
from api.ingestion.visitkorea_likes.client import CollectionCounts, VisitKoreaError, fetch_likes
from api.jobs import locks
from shared.db.session import service_db_session


def collect_to_db(
    started_at: datetime, *, locked_engine: Engine, http_client: httpx2.Client | None = None,
    counts: CollectionCounts | None = None,
) -> CollectionCounts:
    """호출자가 좋아요 수집 잠금을 보유한 상태에서 검증된 회차를 저장한다."""
    counts = counts if counts is not None else CollectionCounts()
    with locked_engine.begin() as db:
        job_id = store.start_job(db, started_at)

    scanned = 0
    try:
        records = fetch_likes(counts, http_client)
        scanned = len(records)
        with locked_engine.begin() as db:
            matched = store.save_likes(db, job_id, started_at, records)
            store.finish_job(db, job_id, datetime.now(KST), scanned, matched)
        counts.matched = matched
    except (VisitKoreaError, SQLAlchemyError) as error:
        code = str(error) if isinstance(error, VisitKoreaError) else "DB_ERROR"
        with locked_engine.begin() as db:
            store.finish_job(db, job_id, datetime.now(KST), scanned or counts.received, 0, error=code)
        raise VisitKoreaError(code) from None

    return counts


def main(*, http_client: httpx2.Client | None = None) -> int:
    counts = CollectionCounts()
    status, exit_code = "failed", 1
    try:
        with service_db_session() as db:
            if db.scalar(locks.FESTIVAL_LIKES):
                collect_to_db(datetime.now(KST), locked_engine=db.get_bind(), http_client=http_client, counts=counts)
                status, exit_code = "success", 0
            else:
                status, exit_code = "locked", 3
    except (ValueError, SQLAlchemyError, VisitKoreaError):
        status, exit_code = "failed", 1

    print(json.dumps({**asdict(counts), "status": status}))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
