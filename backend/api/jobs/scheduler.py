"""한국 시간 기준으로 실행할 시각이 지난 운영 작업을 한 번 실행한다."""

import argparse
import os
import sys
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timezone
from time import monotonic

from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause

from api.ingestion.festivals import collect
from api.ingestion.festivals.normalize import KST
from api.ingestion.seoul_culture import collect as seoul_culture
from api.jobs import locks, retention
from api.jobs.maintain_companions import maintain_companions
from api.jobs.purge_route_results import DEFAULT_PURGE_AFTER_HOURS, RouteStore
from api.recommend.five_types import cli as five_types
from api.services import withdrawal_log
from shared.db.session import service_db_session


class JobLocked(Exception):
    pass


@dataclass(frozen=True)
class Job:
    name: str
    lock: TextClause
    run: Callable[[Session, datetime], dict[str, int]]
    daily: bool = False
    enabled: Callable[[], bool] | None = None


def _purge_routes(db: Session, now: datetime) -> dict[str, int]:
    count = RouteStore(lambda: nullcontext(db)).purge_expired(now, after_hours=DEFAULT_PURGE_AFTER_HOURS)
    if count is None:
        raise JobLocked
    return {"processed": count}


def _sweep(db: Session, now: datetime) -> dict[str, int]:
    # 경로 결과의 UPDATE(013 트리거)와 요청의 DELETE(022 CASCADE)가 경합하지 않게 한다.
    if not db.scalar(locks.ROUTE_RESULTS) or not db.scalar(locks.COMPANIONS):
        raise JobLocked
    return retention.sweep(db, now)


def _collect_festivals(db: Session, now: datetime) -> dict[str, int]:
    job = collect.collect_to_db(date(now.year, 1, 1), locked_engine=db.get_bind())
    return {"scanned": job.scanned, "inserted": job.inserted, "updated": job.updated, "rejected": job.rejected}


def _collect_seoul_culture(db: Session, now: datetime) -> dict[str, int]:
    job = seoul_culture.collect_to_db(now, locked_engine=db.get_bind())
    return {"scanned": job.scanned, "inserted": job.inserted, "updated": job.updated, "rejected": job.rejected}


def _five_types_enabled() -> bool:
    return os.environ.get("FIVE_TYPES_AUTO", "").strip().lower() == "true" and bool(
        os.environ.get("OPENAI_API_KEY", "").strip()
    )


def _classify_five_types(db: Session, now: datetime) -> dict[str, int]:
    max_calls = int(os.environ.get("FIVE_TYPES_DAILY_MAX_CALLS", "").strip() or "30")
    if max_calls < 0:
        raise ValueError("FIVE_TYPES_DAILY_MAX_CALLS는 0 이상이어야 합니다.")
    connection = db.connection()
    ids = five_types.select_public_ids(connection, live_on=now.date(), unclassified_only=True) if max_calls else []
    if not ids:
        return {"calls": 0}
    slot = now.replace(hour=6, minute=0, second=0, microsecond=0)
    # 호출 전에 별도 트랜잭션으로 당일 예산을 확보한다. 배치가 중단돼도 같은 날 다시 청구하지 않는다.
    with service_db_session() as budget_db:
        reserved = budget_db.scalar(text("""
            INSERT INTO public.scheduled_job_runs (job_name, last_success_slot)
            VALUES ('classify_five_types_budget', :slot)
            ON CONFLICT (job_name) DO UPDATE SET last_success_slot = EXCLUDED.last_success_slot
            WHERE scheduled_job_runs.last_success_slot < EXCLUDED.last_success_slot
            RETURNING true
        """), {"slot": slot})
    if not reserved:
        return {"calls": 0}
    return five_types.classify_v17_batch(connection, ids, max_calls=max_calls, llm=five_types.build_v17_client())


def _prune_withdrawal_log(db: Session, now: datetime) -> dict[str, int]:
    # 탈퇴 기록은 DB 밖 파일이다. 잠금은 실행기 두 개가 같은 파일을 동시에 줄이지 않게 할 때만 쓴다.
    return {"deleted": withdrawal_log.prune(now)}


JOBS = (
    Job("purge_route_results", locks.ROUTE_RESULTS, _purge_routes),
    Job("maintain_companions", locks.COMPANIONS, maintain_companions),
    Job("retention", locks.RETENTION, _sweep, daily=True),
    Job("prune_withdrawal_log", locks.WITHDRAWAL_LOG, _prune_withdrawal_log, daily=True),
    Job("collect_festivals", locks.FESTIVALS, _collect_festivals, daily=True),
    Job("collect_seoul_culture", locks.FESTIVALS, _collect_seoul_culture, daily=True, enabled=seoul_culture.enabled),
    Job("classify_five_types", locks.FIVE_TYPES, _classify_five_types, daily=True, enabled=_five_types_enabled),
)


def _run_once(job: Job, slot: datetime, now: datetime) -> dict[str, int] | None:
    with service_db_session() as db:
        if not db.scalar(job.lock):
            raise JobLocked
        previous = db.scalar(text("""
            SELECT last_success_slot FROM public.scheduled_job_runs WHERE job_name = :name
        """), {"name": job.name})
        if previous is not None and previous >= slot:
            return None

        counts = job.run(db, now)
        db.execute(text("""
            INSERT INTO public.scheduled_job_runs (job_name, last_success_slot) VALUES (:name, :slot)
            ON CONFLICT (job_name) DO UPDATE SET last_success_slot = EXCLUDED.last_success_slot
        """), {"name": job.name, "slot": slot})
    return counts


def run_due(now: datetime | None = None) -> int:
    now = (now or datetime.now(timezone.utc)).astimezone(KST)
    hourly_slot = now.replace(minute=0, second=0, microsecond=0)
    daily_slot = hourly_slot.replace(hour=6)
    failed = locked = False

    for job in JOBS:
        slot = daily_slot if job.daily else hourly_slot
        if slot > now or (job.enabled is not None and not job.enabled()):
            continue

        started = monotonic()
        counts = None
        try:
            counts = _run_once(job, slot, now)
            status = "ok" if counts is not None else "already_done"
        except JobLocked:
            locked = True
            status = "locked"
        except Exception:
            failed = True
            status = "error"

        # 예외·본문·공급원 데이터 대신 고정된 상태와 집계만 출력한다.
        fields = "".join(f" {name}={count}" for name, count in (counts or {}).items())
        elapsed = round((monotonic() - started) * 1000)
        print(f"{job.name} status={status} slot={slot.isoformat()} duration_ms={elapsed}{fields}",
              file=sys.stderr if status in {"error", "locked"} else sys.stdout, flush=True)

    if failed:
        return 1
    return 3 if locked else 0


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    return run_due()


if __name__ == "__main__":
    raise SystemExit(main())
