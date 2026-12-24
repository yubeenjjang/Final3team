from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, column, select, table
from sqlalchemy.dialects.postgresql import insert
from ulid import ULID

from api.ingestion.festivals.store import (
    DATA_SOURCES, FESTIVALS, FESTIVAL_SOURCES, INGESTION_JOBS, SOURCE_FESTIVALS,
    SOURCE_ID as TOURAPI_SOURCE_ID,
)
from api.ingestion.visitkorea_likes.client import FestivalLikes, VisitKoreaError

SOURCE_ID = "trend_visitkorea"
FESTIVAL_TRENDS = table(
    "festival_trends",
    *(column(name) for name in (
        "source_id", "job_id", "crawled_at", "raw_title", "source_rank",
        "mention_count", "festival_id", "match_status", "match_rule",
    )),
    schema="public",
)


def start_job(db: Connection, started_at: datetime) -> str:
    db.execute(insert(DATA_SOURCES).values(
        source_id=SOURCE_ID, name="대한민국 구석구석", provider_org="한국관광공사",
        scope="national", is_realtime=False, refresh_s=86400,
    ).on_conflict_do_nothing(index_elements=[DATA_SOURCES.c.source_id]))
    job_id = f"job_{ULID()}"
    db.execute(INGESTION_JOBS.insert().values(
        job_id=job_id, source_id=SOURCE_ID, started_at=started_at, status="running",
    ))
    return job_id


def finish_job(
    db: Connection, job_id: str, ended_at: datetime, scanned: int, inserted: int, *, error: str | None = None,
) -> None:
    db.execute(INGESTION_JOBS.update().where(INGESTION_JOBS.c.job_id == job_id).values(
        ended_at=ended_at, status="failed" if error else "success",
        scanned=scanned, inserted=inserted, rejected=scanned - inserted,
        error=[{"content_id": None, "stage": SOURCE_ID, "code": error}] if error else None,
    ))
    if error is None:
        db.execute(DATA_SOURCES.update().where(DATA_SOURCES.c.source_id == SOURCE_ID).values(
            last_success_at=ended_at,
        ))


def save_likes(db: Connection, job_id: str, crawled_at: datetime, records: Sequence[FestivalLikes]) -> int:
    sources = FESTIVAL_SOURCES.c
    matches = {
        row.source_item_id: (row.festival_id, row.title[:200])
        for row in db.execute(
            select(sources.source_item_id, sources.festival_id, FESTIVALS.c.title)
            .select_from(SOURCE_FESTIVALS)
            .where(sources.source_id == TOURAPI_SOURCE_ID,
                   sources.source_item_id.in_([record.source_item_id for record in records]))
        )
    }
    if not matches:
        raise VisitKoreaError("NO_MATCHES")

    titles = {title for _, title in matches.values()}
    used_titles: set[str] = set()
    rows = []
    for record in records:
        match = matches.get(record.source_item_id)
        if match is None:
            continue
        festival_id, title = match
        raw_title = title
        # 원래 제목을 우선 보존하고 유일 키가 겹치는 행에만 회차 내 순번을 붙인다.
        if raw_title in used_titles:
            suffix = f" [{record.rank}]"
            raw_title = title[:200 - len(suffix)] + suffix
            attempt = 1
            while raw_title in titles or raw_title in used_titles:
                attempt += 1
                suffix = f" [{record.rank}-{attempt}]"
                raw_title = title[:200 - len(suffix)] + suffix
        used_titles.add(raw_title)
        rows.append(dict(
            source_id=SOURCE_ID, job_id=job_id, crawled_at=crawled_at, raw_title=raw_title,
            source_rank=record.rank, mention_count=record.count, festival_id=festival_id,
            match_status="matched", match_rule="source_item_id",
        ))
    db.execute(FESTIVAL_TRENDS.insert(), rows)
    return len(rows)
