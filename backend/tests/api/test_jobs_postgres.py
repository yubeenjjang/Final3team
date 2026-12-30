import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from api.jobs import locks, retention, scheduler
from api.ingestion.festivals.store import JobResult
from api.recommend.nol_types import cli as nol_types

pytestmark = pytest.mark.db


@pytest.fixture
def jobs_engine():
    url = make_url(os.environ.get("TEST_DB_MIGRATION_URL") or os.environ["TEST_DB_URL"]).set(drivername="postgresql+psycopg")
    engine = create_engine(url, hide_parameters=True)
    try:
        yield engine
    finally:
        engine.dispose()


def test_postgres_competing_runners_share_lock_and_success_slot(jobs_engine, monkeypatch):
    @contextmanager
    def service_session():
        with Session(jobs_engine) as db, db.begin():
            db.execute(text("SET LOCAL ROLE noldaga_service"))
            yield db

    entered, release = Event(), Event()

    def run(db, now):
        entered.set()
        assert release.wait(timeout=10)
        return {"processed": 1}

    monkeypatch.setattr(scheduler, "service_db_session", service_session)
    job = scheduler.Job("test_" + uuid4().hex, locks.COMPANIONS, run)
    slot = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(scheduler._run_once, job, slot, slot)
            try:
                assert entered.wait(timeout=10)
                with pytest.raises(scheduler.JobLocked):
                    scheduler._run_once(job, slot, slot)
            finally:
                release.set()
            assert future.result(timeout=10) == {"processed": 1}
        assert scheduler._run_once(job, slot, slot) is None
    finally:
        with jobs_engine.begin() as db:
            db.execute(text("DELETE FROM public.scheduled_job_runs WHERE job_name = :name"), {"name": job.name})


def test_w100_daily_sources_run_in_order_and_retry_failed_source(jobs_engine, monkeypatch):
    monkeypatch.setenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", "true")
    @contextmanager
    def service_session():
        with Session(jobs_engine) as db, db.begin():
            db.execute(text("SET LOCAL ROLE noldaga_service"))
            yield db

    calls = []
    failed = True

    def tourapi(*args, **kwargs):
        nonlocal failed
        calls.append("tourapi")
        if failed:
            failed = False
            raise RuntimeError("temporary provider failure")
        return JobResult("tourapi-test", "success", 2, 2, 0, 0)

    def seoul(*args, **kwargs):
        calls.append("seoul_culture")
        return JobResult("seoul-test", "success", 1, 0, 1, 0)

    def classify(*args):
        calls.append("classify")
        return {"processed": 1}

    monkeypatch.setattr(scheduler, "service_db_session", service_session)
    monkeypatch.setattr(scheduler.collect, "collect_to_db", tourapi)
    monkeypatch.setattr(scheduler.seoul_culture, "collect_to_db", seoul)
    monkeypatch.setattr(scheduler, "JOBS", tuple(
        replace(job, enabled=lambda: True) if job.name == "collect_seoul_culture"
        else replace(job, run=classify) if job.name == "classify_nol_types"
        else job
        for job in scheduler.JOBS
        if job.name in {"collect_festivals", "collect_seoul_culture", "classify_nol_types"}
    ))
    now = datetime.fromisoformat("2027-01-01T06:00:00+09:00")
    retry = now + timedelta(hours=1)
    try:
        assert scheduler.run_due(now) == 1
        assert scheduler.run_due(retry) == 0
        assert calls == ["tourapi", "seoul_culture", "tourapi", "classify"]
        assert scheduler.run_due(retry) == 0
        assert calls == ["tourapi", "seoul_culture", "tourapi", "classify"]
    finally:
        with jobs_engine.begin() as db:
            db.execute(text("""
                DELETE FROM public.scheduled_job_runs
                WHERE job_name IN ('collect_festivals', 'collect_seoul_culture', 'classify_nol_types')
            """))


def test_nol_types_daily_job_saves_only_changed_festival_sources(jobs_engine, monkeypatch, capsys):
    monkeypatch.setenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", "true")
    tourapi = Mock(return_value={"scanned": 0})
    seoul = Mock(return_value={"scanned": 0})
    jobs = {job.name: job for job in scheduler.JOBS}
    monkeypatch.setattr(scheduler, "JOBS", (
        replace(jobs["collect_festivals"], run=tourapi),
        replace(jobs["collect_seoul_culture"], run=seoul, enabled=lambda: True),
        jobs["classify_nol_types"],
    ))
    now = datetime.fromisoformat("2027-01-01T06:00:00+09:00")
    next_day = now + timedelta(days=1)
    changed = f"fst_{uuid4().hex[:12]}"
    unchanged = f"fst_{uuid4().hex[:12]}"
    ids = [changed, unchanged]
    tag_counts = text("""
        SELECT festival_id, count(*), count(DISTINCT source_checksum)
        FROM public.festival_tags
        WHERE festival_id = ANY(:ids) AND prompt_version = 'nol-types-v1'
        GROUP BY festival_id
    """)
    last_slot = text("""
        SELECT last_success_slot FROM public.scheduled_job_runs WHERE job_name = 'classify_nol_types'
    """)

    # 바깥 트랜잭션을 연결 종료 때 롤백해 축제와 정기 작업 기록을 함께 정리한다.
    with jobs_engine.connect() as connection:
        connection.execute(text("""
            INSERT INTO public.data_sources (source_id, name, scope, is_realtime)
            VALUES ('tourapi', 'TourAPI', 'national', false) ON CONFLICT (source_id) DO NOTHING
        """))
        connection.execute(text("""
            INSERT INTO public.festivals (
                festival_id, title, region_code, category, source_class_level2, source_class_code,
                review_status, published_at, start_date, end_date, event_status
            ) VALUES (
                :id, '마을 축제', 'SEOUL', 'festival', 'EV01', 'EV010500',
                'approved', :now, :day, :end, 'upcoming'
            )
        """), [{"id": festival_id, "now": now, "day": now.date(), "end": next_day.date()}
               for festival_id in ids])
        connection.execute(text("""
            INSERT INTO public.festival_source_texts (festival_id, source_id, field, text, raw_checksum, fetched_at)
            VALUES (:id, 'tourapi', 'program', '에어바운스 체험', 'original', :now)
        """), [{"id": festival_id, "now": now} for festival_id in ids])
        connection.execute(text("SET LOCAL ROLE noldaga_service"))

        @contextmanager
        def service_session():
            with Session(bind=connection, join_transaction_mode="create_savepoint") as db, db.begin():
                yield db

        monkeypatch.setattr(scheduler, "service_db_session", service_session)

        assert scheduler.run_due(now) == 0
        assert "processed=2 blocked=0 inserted=10 skipped=0" in capsys.readouterr().out
        assert set(connection.execute(tag_counts, {"ids": ids})) == {(changed, 5, 1), (unchanged, 5, 1)}
        assert connection.scalar(last_slot) == now

        connection.execute(text("""
            UPDATE public.festival_source_texts SET text = '에어바운스와 공예 체험'
            WHERE festival_id = :id
        """), {"id": changed})

        assert scheduler.run_due(next_day) == 0
        assert "processed=2 blocked=0 inserted=5 skipped=5" in capsys.readouterr().out
        assert set(connection.execute(tag_counts, {"ids": ids})) == {(changed, 10, 2), (unchanged, 5, 1)}
        assert connection.scalar(last_slot) == next_day
        assert tourapi.call_count == seoul.call_count == 2

        connection.execute(text("""
            UPDATE public.festival_source_texts SET text = '에어바운스 체험'
            WHERE festival_id = :id
        """), {"id": changed})
        assert scheduler.run_due(next_day + timedelta(days=1)) == 0
        assert "processed=2 blocked=0 inserted=5 skipped=5" in capsys.readouterr().out
        assert set(connection.execute(tag_counts, {"ids": ids})) == {(changed, 15, 2), (unchanged, 5, 1)}
        checksums = connection.execute(text("""
            SELECT source_checksum FROM public.festival_tags
            WHERE festival_id = :id AND tag = 'family_relaxed' AND prompt_version = 'nol-types-v1'
            ORDER BY decided_at DESC NULLS LAST, tag_id DESC
        """), {"id": changed}).scalars().all()
        assert checksums[0] == checksums[2] != checksums[1]

        assert scheduler.run_due(next_day + timedelta(days=2)) == 0
        assert "processed=2 blocked=0 inserted=0 skipped=10" in capsys.readouterr().out
        assert set(connection.execute(tag_counts, {"ids": ids})) == {(changed, 15, 2), (unchanged, 5, 1)}


def test_nol_types_saves_changed_score_when_only_the_lexicon_changes(jobs_engine):
    target, other = [f"fst_{uuid4().hex[:12]}" for _ in range(2)]
    with jobs_engine.connect() as db:
        db.execute(text("SET LOCAL ROLE noldaga_service"))
        db.execute(text("""
            INSERT INTO public.festivals (
                festival_id, title, region_code, category, source_class_level2, review_status, published_at
            ) VALUES
                (:target, '사물놀이 공연', 'SEOUL', 'festival', 'EV01', 'approved', now()),
                (:other, '다른 행사', 'SEOUL', 'festival', 'EV01', 'approved', now())
        """), {"target": target, "other": other})

        first = nol_types.run(db, [target], dry_run=False)
        db.execute(text("UPDATE public.festivals SET title = '사물 전시' WHERE festival_id = :id"), {"id": other})
        second = nol_types.run(db, [target], dry_run=False)
        third = nol_types.run(db, [target], dry_run=False)
        first_family = next(row for row in first["festivals"][0]["decisions"] if row["tag"] == "family_relaxed")
        second_family = next(row for row in second["festivals"][0]["decisions"] if row["tag"] == "family_relaxed")
        assert first_family["source_checksum"] == second_family["source_checksum"]
        assert first_family["answers"]["raw_score"] > second_family["answers"]["raw_score"]
        scores = db.execute(text("""
            SELECT (answers->>'raw_score')::float FROM public.festival_tags
            WHERE festival_id = :id AND tag = 'family_relaxed' AND prompt_version = 'nol-types-v1'
            ORDER BY decided_at DESC NULLS LAST, tag_id DESC
        """), {"id": target}).scalars().all()
        assert scores == [second_family["answers"]["raw_score"], first_family["answers"]["raw_score"]]
        assert (third["inserted"], third["skipped"]) == (0, 5)


def test_postgres_daily_route_retention_and_dependencies(jobs_engine):
    suffix = uuid4().hex[:12]
    ids = {"festival": f"fst_{suffix}", "incident": f"inc_{suffix}", "old": f"rr_{suffix}old",
           "fresh": f"rr_{suffix}fresh", "audit": f"rr_{suffix}audit"}
    with Session(jobs_engine) as db:
        db.execute(text("SET LOCAL ROLE noldaga_service"))
        db.execute(text("""
            INSERT INTO public.festivals (festival_id, title, start_date, end_date, region_code)
            VALUES (:festival, '시험 축제', CURRENT_DATE, CURRENT_DATE, '11')
        """), ids)
        db.execute(text("""
            INSERT INTO public.incident_logs
                (incident_id, failure_domain, detected_at, detection_rule, injected_test, before_metrics)
            VALUES (:incident, 'internal_route', now(), 'test', true, '{}')
        """), ids)
        db.execute(text("""
            INSERT INTO public.route_requests
                (route_request_id, request_id, festival_id, origin_type, destination_type,
                 origin_place_hash, destination_place_hash, travel_mode, route_key, status, submitted_at,
                 incident_id, shared_from, access_token_hash, is_mock)
            SELECT id, id, :festival, 'user', 'user', 'hash-a', 'hash-b', 'walk', 'test', 'ready', age,
                   incident_id, shared_from, repeat('a', 64), true
            FROM (VALUES (:old, now() - interval '720 hours', NULL, NULL),
                         (:fresh, now() - interval '719 hours', NULL, :old),
                         (:audit, now() - interval '720 hours', :incident, NULL))
                 AS source(id, age, incident_id, shared_from)
        """), ids)
        db.execute(text("""
            INSERT INTO public.route_results (route_request_id, provider, provider_tier, candidates,
                route_hash, source_type, queried_at, validation_status, is_mock)
            VALUES (:old, 'mock_adapter', 'mock', '[]', 'test', 'fresh', now(), 'verified_basic', true)
        """), ids)
        now = db.scalar(text("SELECT now()"))
        counts = retention.sweep(db, now)
        assert counts["route_requests"] >= 1 and counts["incident_routes"] >= 1
        assert db.execute(text("""
            SELECT route_request_id, origin_place_hash, destination_place_hash, shared_from, status
            FROM public.route_requests WHERE route_request_id IN (:old, :fresh, :audit) ORDER BY route_request_id
        """), ids).all() == [
            (ids["audit"], None, None, None, "ready"),
            (ids["fresh"], "hash-a", "hash-b", None, "ready"),
        ]
        assert db.scalar(text("SELECT count(*) FROM public.route_results WHERE route_request_id = :old"), ids) == 0


def test_postgres_chat_friend_and_notification_cutoffs_and_rls(jobs_engine):
    suffix = uuid4().hex[:12]
    values = {"alice": uuid4(), "bob": uuid4(), "room": f"crm_{suffix}", "old": f"frq_{suffix}old",
              "recent": f"frq_{suffix}recent", "accepted": f"frq_{suffix}kept"}
    values.update(alice_email=f"{values['alice']}@example.test", bob_email=f"{values['bob']}@example.test")
    with Session(jobs_engine) as db:
        db.execute(text("SET LOCAL ROLE noldaga_service"))
        db.execute(text("""
            INSERT INTO public.users (user_id, email, password_hash)
            VALUES (:alice, :alice_email, 'test'), (:bob, :bob_email, 'test')
        """), values)
        db.execute(text("""
            INSERT INTO public.friend_requests (request_id, from_user, to_user, status, responded_at)
            VALUES (:old, :alice, :bob, 'rejected', now() - interval '720 hours'),
                   (:recent, :alice, :bob, 'cancelled', now() - interval '719 hours'),
                   (:accepted, :alice, :bob, 'accepted', now() - interval '721 hours')
        """), values)
        db.execute(text("""
            INSERT INTO public.chat_rooms (room_id, room_type, name, owner_id)
            VALUES (:room, 'friend_group', 'test', :alice)
        """), values)
        db.execute(text("""
            INSERT INTO public.chat_members (room_id, user_id, role, status, joined_at)
            VALUES (:room, :alice, 'owner', 'joined', now() - interval '31 days')
        """), values)
        db.execute(text("""
            INSERT INTO public.chat_messages (room_id, seq, msg_type, body, created_at)
            VALUES (:room, 1, 'system', 'old', now() - interval '720 hours'),
                   (:room, 2, 'system', 'recent', now() - interval '719 hours')
        """), values)
        db.execute(text("""
            INSERT INTO public.notifications (user_id, type, ref_type, ref_id, created_at)
            VALUES (:alice, 'room_invited', 'chat_room', :room, now() - interval '2160 hours'),
                   (:alice, 'room_invited', 'chat_room', :room, now() - interval '2159 hours')
        """), values)
        retention.sweep(db, db.scalar(text("SELECT now()")))
        assert db.execute(text("""
            SELECT seq, body, deleted_at IS NOT NULL FROM public.chat_messages WHERE room_id = :room ORDER BY seq
        """), values).all() == [(1, None, True), (2, "recent", False)]
        assert set(db.execute(text("""
            SELECT request_id FROM public.friend_requests WHERE from_user = :alice
        """), values).scalars()) == {values["recent"], values["accepted"]}

        db.execute(text("SET LOCAL ROLE noldaga_app"))
        for uid, expected in ((values["alice"], 1), (values["bob"], 0)):
            db.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(uid)})
            for table in ("notifications", "chat_messages"):
                key = "ref_id" if table == "notifications" else "room_id"
                assert db.scalar(text(f"SELECT count(*) FROM public.{table} WHERE {key} = :room"), values) == expected


def test_postgres_checkpoints_expire_by_latest_thread_activity(jobs_engine):
    suffix = uuid4().hex[:12]
    values = {"old": f"cv_{suffix}old", "active": f"cv_{suffix}active", "queued": f"cv_{suffix}queued",
              "orphan": f"cv_{suffix}orphan", "recent_run": f"run_{suffix}new", "old_run": f"run_{suffix}old"}
    with Session(jobs_engine) as db:
        # 전용 일회용 DB에서 PostgresSaver가 제공하는 테이블 모양을 재현하고 롤백한다.
        db.execute(text("CREATE SCHEMA langgraph"))
        db.execute(text("CREATE TABLE langgraph.checkpoints (thread_id text, checkpoint jsonb)"))
        db.execute(text("CREATE TABLE langgraph.checkpoint_blobs (thread_id text)"))
        db.execute(text("CREATE TABLE langgraph.checkpoint_writes (thread_id text)"))
        db.execute(text("GRANT USAGE ON SCHEMA langgraph TO noldaga_service"))
        db.execute(text("GRANT SELECT, DELETE ON ALL TABLES IN SCHEMA langgraph TO noldaga_service"))
        db.execute(text("""
            INSERT INTO langgraph.checkpoints (thread_id, checkpoint)
            SELECT id, jsonb_build_object('ts', now() - age)
            FROM (VALUES (:old, interval '168 hours'), (:active, interval '169 hours'),
                         (:active, interval '167 hours'), (:queued, interval '169 hours')) AS v(id, age)
        """), values)
        for table in ("checkpoint_blobs", "checkpoint_writes"):
            db.execute(text(f"INSERT INTO langgraph.{table} VALUES (:old), (:active), (:queued), (:orphan)"), values)
        db.execute(text("""
            INSERT INTO public.assistant_runs (run_id, request_id, conversation_id, run_token_hash, message, queued_at)
            VALUES (:recent_run, :recent_run, :queued, 'test', 'test', now()),
                   (:old_run, :old_run, :orphan, 'test', 'test', now() - interval '168 hours')
        """), values)
        db.execute(text("SET LOCAL ROLE noldaga_service"))
        now = db.scalar(text("SELECT now()"))
        assert retention.sweep(db, now)["checkpoint_threads"] == 2
        assert retention.sweep(db, now)["checkpoint_threads"] == 0
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            assert set(db.execute(text(f"SELECT thread_id FROM langgraph.{table}")).scalars()) == {
                values["active"], values["queued"],
            }


def test_postgres_daily_retention_cutoffs_and_worker_independent_purge(jobs_engine):
    suffix = uuid4().hex[:12]
    args = {"uid": uuid4(), "festival": f"fst_{suffix}", "source": f"test_{suffix}", "key": suffix}
    with Session(jobs_engine) as db:
        db.execute(text("SET LOCAL ROLE noldaga_service"))
        db.execute(text("""
            INSERT INTO public.users (user_id, email, password_hash)
            VALUES (:uid, :key || '@example.test', 'fixture')
        """), args)
        db.execute(text("""
            INSERT INTO public.festivals (festival_id, title, region_code)
            VALUES (:festival, '보존 시험', 'SEOUL')
        """), args)
        db.execute(text("""
            INSERT INTO public.data_sources (source_id, name, scope, is_realtime)
            VALUES (:source, '보존 시험', 'national', true)
        """), args)
        db.execute(text("""
            INSERT INTO public.refresh_tokens (token_id, user_id, token_hash, expires_at, revoked_at)
            VALUES ('rt_' || :key || 'old', :uid, :key || 'old', now() - interval '168 hours', NULL),
                   ('rt_' || :key || 'new', :uid, :key || 'new', now() - interval '167 hours', NULL),
                   ('rt_' || :key || 'revoked', :uid, :key || 'revoked', now() - interval '8 days', now())
        """), args)
        db.execute(text("""
            INSERT INTO public.realtime_snapshots
              (source_id, data_type, target_type, target_id, received_at, payload, payload_hash, sample_kind)
            VALUES (:source, 'weather', 'festival', 'old', now() - interval '168 hours', '{}', 'old', 'mock'),
                   (:source, 'weather', 'festival', 'new', now() - interval '167 hours', '{}', 'new', 'mock')
        """), args)
        db.execute(text("""
            INSERT INTO public.route_cache_entries (cache_key, festival_id, route_hash, provider, created_at, valid_until)
            VALUES (:key || 'old', :festival, 'old', 'mock_adapter', now() - interval '720 hours', now()),
                   (:key || 'new', :festival, 'new', 'mock_adapter', now() - interval '719 hours', now())
        """), args)
        db.execute(text("""
            INSERT INTO public.festival_trends (source_id, crawled_at, raw_title, source_rank, match_status)
            VALUES (:source, now() - interval '720 hours', '만료', 1, 'unmatched'),
                   (:source, now() - interval '719 hours', '유효', 1, 'unmatched')
        """), args)
        db.execute(text("""
            INSERT INTO public.route_query_metrics
              (phase, window_at, offered_requests, accepted_count, valid_completed_count, rejections, timeouts,
               errors, unique_route_keys, backend_execution_count, shared_request_count, cache_hits, is_mock)
            SELECT phase, now() - age, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, true
            FROM (VALUES ('live', interval '720 hours'), ('live', interval '719 hours'),
                         ('fault', interval '720 hours')) AS sample(phase, age)
        """))
        db.execute(text("""
            INSERT INTO public.assistant_runs
              (run_id, request_id, user_id, conversation_id, queued_at, run_status, run_kind,
               message, answer, result)
            SELECT 'run_' || :key || suffix, :key || suffix, :uid, 'cv_' || :key, now() - age,
                   'succeeded', 'visit_course', '질문', '답변', '{}'::jsonb
            FROM (VALUES ('old', interval '720 hours'), ('new', interval '719 hours')) AS sample(suffix, age)
        """), args)

        now = db.scalar(text("SELECT now()"))
        counts = retention.sweep(db, now)
        tables = ("refresh_tokens", "realtime_snapshots", "route_cache_entries", "festival_trends",
                  "route_query_metrics", "assistant_runs")
        assert all(counts[table] >= 1 for table in tables)
        assert db.scalars(text("""
            SELECT token_hash FROM public.refresh_tokens WHERE user_id = :uid ORDER BY token_hash
        """), args).all() == [suffix + "new", suffix + "revoked"]
        assert db.scalars(text("""
            SELECT target_id FROM public.realtime_snapshots WHERE source_id = :source
        """), args).all() == ["new"]
        assert db.scalars(text("""
            SELECT cache_key FROM public.route_cache_entries WHERE festival_id = :festival
        """), args).all() == [suffix + "new"]
        assert db.scalars(text("""
            SELECT raw_title FROM public.festival_trends WHERE source_id = :source
        """), args).all() == ["유효"]
        assert db.execute(text("""
            SELECT phase, window_at FROM public.route_query_metrics
             WHERE window_at IN (now() - interval '719 hours', now() - interval '720 hours')
             ORDER BY phase
        """)).all() == [("fault", now - timedelta(hours=720)), ("live", now - timedelta(hours=719))]
        assert db.execute(text("""
            SELECT run_status, message, answer, result, purged_at FROM public.assistant_runs
             WHERE user_id = :uid ORDER BY queued_at
        """), args).all() == [
            ("succeeded", None, None, None, now),
            ("succeeded", "질문", "답변", {}, None),
        ]
        repeated = retention.sweep(db, now)
        assert all(repeated[table] == 0 for table in tables)
