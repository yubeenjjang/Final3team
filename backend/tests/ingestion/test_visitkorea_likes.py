import json
import os
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock
from urllib.parse import parse_qs

import httpx2
import pytest
from sqlalchemy import create_engine, text

from api.ingestion.visitkorea_likes import client, collect
from api.ingestion.visitkorea_likes.client import CollectionCounts, VisitKoreaError
from api.jobs import locks, scheduler

NOW = datetime.fromisoformat("2026-12-24T06:00:00+09:00")


def row(number, likes=1):
    return {"cmsCntntsId": str(number), "likeCnt": likes, "ignored": "합성 원문"}


def page(total, rows):
    return {"totalCnt": total, "resultList": rows}


def synthetic_http(*pages):
    def respond(request):
        result = next(responses)
        requests.append(request)
        if isinstance(result, int):
            return httpx2.Response(result)
        if result == "timeout":
            raise httpx2.ReadTimeout("시험용", request=request)
        return httpx2.Response(200, json=result)

    responses = iter(pages)
    requests = []
    return httpx2.Client(transport=httpx2.MockTransport(respond)), requests


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    sleep = Mock()
    monkeypatch.setattr(client, "sleep", sleep)
    return sleep


@pytest.mark.parametrize("temporary", [503, "timeout"])
def test_paginated_form_request_and_retry(temporary, waits):
    first_page = [row(n) for n in range(1, 12)] + [row(11, 500)]
    second_page = [row(12, 15), row(13, True), row(14, -1), row(15, 0)]
    http, _ = synthetic_http(page(15, first_page), temporary, page(15, second_page))
    # 13개는 총 15개의 90% 미만이므로 이 응답 그대로는 실패한다.
    with http, pytest.raises(VisitKoreaError, match="INCOMPLETE_LISTING"):
        client.fetch_likes(CollectionCounts(), http)

    waits.reset_mock()
    http, requests = synthetic_http(page(14, first_page), temporary, page(14, [
        row(12, 15), row(13, True), row(14, 0),
    ]))
    counts = CollectionCounts()
    with http:
        records = client.fetch_likes(counts, http)
    assert [record.source_item_id for record in records] == [str(n) for n in (*range(1, 13), 14)]
    assert records[10].count == 1
    assert records[11] == client.FestivalLikes("12", 15, 13)
    assert records[12] == client.FestivalLikes("14", 0, 15)
    assert counts == CollectionCounts(received=15, pages=2)
    assert [call.args for call in waits.call_args_list] == [(1,), (1,)]
    for request, offset in zip(requests, ["0", "12", "12"], strict=True):
        assert str(request.url) == client.URL
        assert request.method == "POST"
        assert request.headers["User-Agent"] == "festival-like-collector/1.0"
        assert request.extensions["timeout"]["read"] == 15.0
        assert parse_qs(request.content.decode(), keep_blank_values=True) == {
            "startIdx": [offset], "searchType": ["B"], "searchDate": [""], "searchArea": [""], "searchCate": [""],
        }


@pytest.mark.parametrize(("response", "code"), [
    ({"totalCnt": "1", "resultList": []}, "INVALID_RESPONSE"),
    (page(1, [5]), "INVALID_RESPONSE"),
    (page(1201, [row(1)]), "PAGE_LIMIT"),
    (page(1, [row(1, "15")]), "INCOMPLETE_LISTING"),
])
def test_invalid_listing(response, code):
    http, requests = synthetic_http(response)
    with http, pytest.raises(VisitKoreaError, match=code):
        client.fetch_likes(CollectionCounts(), http)
    assert len(requests) == 1


@pytest.fixture
def liked_festivals(db_engine):
    with db_engine.begin() as db:
        db.execute(text("""
            INSERT INTO data_sources (source_id, name, scope, is_realtime)
            VALUES ('tourapi', '시험', 'national', false) ON CONFLICT (source_id) DO NOTHING
        """))
        db.execute(text("""
            INSERT INTO festivals (festival_id, title, region_code)
            VALUES ('fst_like01', '동명 축제', 'SEOUL'), ('fst_like02', '동명 축제', 'BUSAN'),
                   ('fst_like03', '동명 축제 [3]', 'SEOUL')
        """))
        db.execute(text("""
            INSERT INTO festival_sources (festival_id, source_id, source_item_id, raw_checksum, fetched_at)
            VALUES ('fst_like01', 'tourapi', '1', 'fixture', now()),
                   ('fst_like02', 'tourapi', '3', 'fixture', now()),
                   ('fst_like03', 'tourapi', '4', 'fixture', now())
        """))
    try:
        yield db_engine
    finally:
        with db_engine.begin() as db:
            db.execute(text("DELETE FROM public.festival_trends WHERE source_id = 'trend_visitkorea'"))
            db.execute(text("DELETE FROM public.ingestion_jobs WHERE source_id = 'trend_visitkorea'"))
            db.execute(text("DELETE FROM public.data_sources WHERE source_id = 'trend_visitkorea'"))


@pytest.mark.db
@pytest.mark.parametrize(("bad_pages", "code"), [
    ([page(13, [row(n) for n in range(1, 13)]), 503, 503], "HTTP_ERROR"),
    ([{"totalCnt": 1, "results": [row(1)]}], "INVALID_RESPONSE"),
    ([page(12, [row(1)])], "INCOMPLETE_LISTING"),
    ([page(2, [row(100), row(101)])], "NO_MATCHES"),
    ([page(2, [row(1, 0), row(3, 0)])], "NO_LIKES"),
    ([page(1, [row(1, 2**31)])], "DB_ERROR"),
])
def test_failed_collection_leaves_previous_round(liked_festivals, bad_pages, code):
    engine = liked_festivals
    http, _ = synthetic_http(page(4, [row(1, 22), row(2, 42), row(3, 9), row(4, 7)]))
    with http:
        counts = collect.collect_to_db(NOW, locked_engine=engine, http_client=http)
    assert counts == CollectionCounts(received=4, matched=3, pages=1)

    http, _ = synthetic_http(*bad_pages)
    with http, pytest.raises(VisitKoreaError, match=code):
        collect.collect_to_db(NOW + timedelta(days=1), locked_engine=engine, http_client=http)
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT festival_id, raw_title, source_rank, mention_count, crawled_at, match_status, match_rule
            FROM public.festival_trends WHERE source_id = 'trend_visitkorea' ORDER BY source_rank
        """)).all() == [
            ("fst_like01", "동명 축제", 1, 22, NOW, "matched", "source_item_id"),
            ("fst_like02", "동명 축제 [3-2]", 3, 9, NOW, "matched", "source_item_id"),
            ("fst_like03", "동명 축제 [3]", 4, 7, NOW, "matched", "source_item_id"),
        ]
        jobs = db.execute(text("""
            SELECT status, scanned, inserted, rejected, error FROM public.ingestion_jobs
            WHERE source_id = 'trend_visitkorea' ORDER BY started_at
        """)).all()
        assert jobs[0] == ("success", 4, 3, 1, None)
        assert jobs[1].status == "failed"
        assert jobs[1].inserted == 0
        assert jobs[1].error[0]["code"] == code
        assert "합성 원문" not in str(jobs)


@pytest.mark.db
def test_cli_status_codes_and_shared_lock(liked_festivals, capsys):
    with liked_festivals.begin() as lock:
        assert lock.scalar(locks.FESTIVAL_LIKES)
        assert collect.main() == 3
        assert json.loads(capsys.readouterr().out) == {"received": 0, "matched": 0, "pages": 0, "status": "locked"}

    http, _ = synthetic_http(page(1, [row(1, 0)]))
    with http:
        assert collect.main(http_client=http) == 1
    assert json.loads(capsys.readouterr().out) == {"received": 1, "matched": 0, "pages": 1, "status": "failed"}

    http, _ = synthetic_http(page(1, [row(1, 10)]))
    with http:
        assert collect.main(http_client=http) == 0
    assert json.loads(capsys.readouterr().out) == {"received": 1, "matched": 1, "pages": 1, "status": "success"}


@pytest.mark.db
def test_scheduler_retries_likes_without_blocking_other_jobs(liked_festivals, monkeypatch):
    monkeypatch.setenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", "true")
    jobs = {job.name: job for job in scheduler.JOBS}
    calls = []
    http, _ = synthetic_http(503, 503, page(1, [row(1, 12)]))

    def run_festivals(db, now):
        calls.append("festivals")
        return {}

    def run_classification(db, now):
        calls.append("classification")
        return {}

    def fetch(counts, http_client):
        calls.append("likes")
        return client.fetch_likes(counts, http)

    monkeypatch.setattr(collect, "fetch_likes", fetch)
    monkeypatch.setattr(scheduler, "JOBS", (
        replace(jobs["collect_festivals"], run=run_festivals),
        jobs["collect_festival_likes"],
        replace(jobs["classify_nol_types"], run=run_classification),
    ))
    try:
        with http:
            assert scheduler.run_due(NOW) == 1
            with liked_festivals.connect() as db:
                assert db.execute(text("""
                    SELECT job_name FROM scheduled_job_runs ORDER BY job_name
                """)).scalars().all() == ["classify_nol_types", "collect_festivals"]
            assert scheduler.run_due(NOW + timedelta(minutes=1)) == 0
            assert scheduler.run_due(NOW + timedelta(minutes=2)) == 0
        assert calls == ["festivals", "likes", "classification", "likes"]
    finally:
        owner = create_engine(os.environ.get("TEST_DB_MIGRATION_URL") or os.environ["TEST_DB_URL"],
                              hide_parameters=True)
        try:
            with owner.begin() as db:
                db.execute(text("""
                    DELETE FROM scheduled_job_runs
                    WHERE job_name IN ('classify_nol_types', 'collect_festivals', 'collect_festival_likes')
                """))
        finally:
            owner.dispose()
