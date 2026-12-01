from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from api.ingestion.festivals import collect
from api.ingestion.festivals.normalize import KST, normalize_festival
from api.ingestion.festivals.store import DETAIL_FIELDS, ErrorEntry, StoredFestival
from api.providers.tourapi import TourApiClient

from .test_i8_collect import TEST_KEY, fixture_response, listing, output_files, run_collector

TODAY = date(2026, 11, 23)
VERSION = datetime(2026, 10, 6, tzinfo=KST)


@pytest.fixture(autouse=True)
def set_test_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", TEST_KEY)


def mock_responses(payload: dict[str, Any]) -> Callable[[httpx2.Request], httpx2.Response]:
    def handler(request: httpx2.Request) -> httpx2.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "searchFestival2":
            return httpx2.Response(200, json=payload)
        content_id = request.url.params["contentId"]
        prefix = {"detailIntro2": "intro", "detailCommon2": "common"}[endpoint]
        return fixture_response(f"{prefix}_{content_id}.json")
    return handler


@pytest.mark.parametrize(
    ("version", "previous", "fetch"),
    [
        (None, None, True),
        (VERSION, StoredFestival(None, "cached", {}), True),
        (VERSION + timedelta(seconds=1), StoredFestival(VERSION, "cached", {}), True),
        (VERSION, StoredFestival(VERSION, "cached", {}), False),
        (VERSION - timedelta(seconds=1), StoredFestival(VERSION, "cached", {}), False),
        (None, StoredFestival(VERSION, "cached", {}), False),
        (None, StoredFestival(None, "cached", {}), False),
    ],
)
def test_I11_refresh_requires_new_item_or_newer_version(
    version: datetime | None, previous: StoredFestival | None, fetch: bool,
) -> None:
    assert collect.should_fetch_details(version, previous) is fetch


def test_I11_same_version_keeps_details_and_checksum() -> None:
    payload = listing()
    items = payload["response"]["body"]["items"]["item"][:2]
    previous = {}
    for item in items:
        record = normalize_festival(item, today=TODAY, details_requested=False)
        details = dict.fromkeys(DETAIL_FIELDS, "기존 상세")
        previous[record.source_item_id] = StoredFestival(record.source_updated_at, "cached", details)
    items[1]["modifiedtime"] = "20261101090000"
    errors: list[ErrorEntry] = []
    with httpx2.Client(transport=httpx2.MockTransport(mock_responses(payload))) as http_client:
        with TourApiClient(http_client) as client:
            unchanged, changed = collect._normalize_items(
                client, items, TODAY, False, Counter(), errors, previous,
            )
            assert client.calls == {"detailCommon2": 1, "detailIntro2": 1}
    assert not errors
    assert unchanged.raw_checksum == "cached"
    assert all(getattr(unchanged, name) == "기존 상세" for name in DETAIL_FIELDS)
    assert changed.raw_checksum != "cached"
    assert changed.source_updated_at == datetime(2026, 11, 1, 9, tzinfo=KST)


def test_I11_detail_error_keeps_saved_details_and_can_retry() -> None:
    payload = listing()
    item = payload["response"]["body"]["items"]["item"][0]
    source_item_id = item["contentid"]
    previous = StoredFestival(VERSION, "cached", dict.fromkeys(DETAIL_FIELDS, "기존 상세"))

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/detailCommon2"):
            return httpx2.Response(503)
        return fixture_response(f"intro_{source_item_id}.json")

    errors: list[ErrorEntry] = []
    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http_client:
        with TourApiClient(http_client) as client:
            [record] = collect._normalize_items(
                client, [item], TODAY, False, Counter(), errors, {source_item_id: previous},
            )
    assert [error["stage"] for error in errors] == ["detailCommon2"]
    assert record.summary == record.venue_name == "기존 상세"
    assert record.source_updated_at == VERSION
    listing_record = normalize_festival(item, today=TODAY, details_requested=False)
    assert collect.should_fetch_details(listing_record.source_updated_at, previous)


@pytest.mark.db
def test_I19_reclassifies_legacy_rows_with_cached_details_and_is_idempotent(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    payload = listing()
    body = payload["response"]["body"]
    items = body["items"]["item"]
    handler = mock_responses(payload)
    assert run_collector(tmp_path / "initial", handler, "--db") == 0
    with db_engine.begin() as connection:
        connection.execute(text("""
            UPDATE festivals SET source_class_level1 = NULL, source_class_level2 = NULL, source_class_code = NULL
        """))
        connection.execute(text("""
            UPDATE festivals SET review_status = 'hidden'
            WHERE festival_id = (SELECT festival_id FROM festival_sources WHERE source_item_id = '3486674')
        """))
        before = connection.execute(text("""
            SELECT source_item_id, raw_checksum, summary, published_at
            FROM festival_sources JOIN festivals USING (festival_id)
        """)).mappings().all()
    previous = {row["source_item_id"]: row for row in before}

    items[0].update(lclsSystm2="EV02", lclsSystm3="EV020100")
    items[1].update(lclsSystm2="EV03", lclsSystm3="EV030100")
    items[2].update(lclsSystm1="", lclsSystm2="", lclsSystm3="")
    items[3].update(lclsSystm2="EV02", lclsSystm3="EV020100")
    items.append(items[1] | {"contentid": "1234567"})
    body["totalCount"] = len(items)

    assert run_collector(tmp_path / "reclassified", handler, "--db", "--no-detail") == 0
    _, report = output_files(tmp_path / "reclassified")
    assert report["calls"] == {"searchFestival2": 1}
    assert "not_festival_class" not in report["issues"]
    assert report["issues"]["class_unverified"] == 1
    assert (report["db"]["inserted"], report["db"]["updated"]) == (1, 5)
    job_id = report["db"]["job_id"]

    assert run_collector(tmp_path / "repeated", handler, "--db", "--no-detail") == 0
    _, repeated = output_files(tmp_path / "repeated")
    assert (repeated["db"]["inserted"], repeated["db"]["updated"]) == (0, 0)
    with db_engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT source_item_id, raw_checksum, summary, category, source_class_level1,
                   source_class_level2, source_class_code, review_status, published_at
            FROM festival_sources JOIN festivals USING (festival_id) ORDER BY source_item_id
        """)).all()
        states = {row[0]: row[3:] for row in rows}
        new_event_published_at = states["1234567"][-1]
        assert new_event_published_at is not None
        assert states == {
            "1234567": ("event", "EV", "EV03", "EV030100", "approved", new_event_published_at),
            "2536122": ("event", "EV", "EV03", "EV030100", "approved", previous["2536122"]["published_at"]),
            "2865122": ("festival", "EV", "EV01", "EV010200", "pending", None),
            "292950": ("unknown", None, None, None, "pending", None),
            "3379778": ("performance", "EV", "EV02", "EV020100", "approved", previous["3379778"]["published_at"]),
            "3486674": ("performance", "EV", "EV02", "EV020100", "hidden", previous["3486674"]["published_at"]),
        }
        for source_id, checksum, summary, *_ in rows:
            if source_id in previous:
                assert (checksum, summary) == (previous[source_id]["raw_checksum"], previous[source_id]["summary"])
        reasons = connection.execute(text("""
            SELECT source_item_id, after_value, actor FROM festival_change_history
            JOIN festival_sources USING (festival_id)
            WHERE field = 'source_classification' ORDER BY source_item_id
        """)).all()
        assert reasons == [
            ("292950", {"reason": "class_unverified", "job_id": job_id}, "ingestion"),
        ]
        assert connection.execute(text("""
            SELECT field, count(*) FROM festival_change_history
            WHERE field IN ('published_at', 'review_status') GROUP BY field ORDER BY field
        """)).all() == [("published_at", 2), ("review_status", 2)]  # 2865122(좌표 범위 밖)도 첫 수집 때 공개됐다가 재분류로 대기

    items[0].update(lclsSystm2="EV01", lclsSystm3="EV010600")
    assert run_collector(tmp_path / "restored", handler, "--db", "--no-detail") == 0
    with db_engine.connect() as connection:
        assert connection.execute(text("""
            SELECT category, review_status, published_at IS NOT NULL
            FROM festival_sources JOIN festivals USING (festival_id) WHERE source_item_id = '3379778'
        """)).one() == ("festival", "approved", True)


@pytest.mark.db
def test_I11_collect_db_refetches_only_changed_item(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    payload = listing()
    items = payload["response"]["body"]["items"]["item"]
    handler = mock_responses(payload)
    first_out = tmp_path / "first"
    assert run_collector(first_out, handler, "--db", "--limit", "2") == 0
    first, first_report = output_files(first_out)
    assert first_report["db"]["inserted"] == 2

    items[1].update(modifiedtime="20261101090000", title="수정한 축제")
    second_out = tmp_path / "second"
    assert run_collector(second_out, handler, "--db", "--limit", "2") == 0
    second, second_report = output_files(second_out)
    assert second_report["calls"] == {"searchFestival2": 1, "detailCommon2": 1, "detailIntro2": 1}
    assert (second_report["db"]["inserted"], second_report["db"]["updated"]) == (0, 1)
    assert second[0] == first[0]
    assert second[1]["title"] == "수정한 축제"

    third_out = tmp_path / "third"
    assert run_collector(third_out, handler, "--db", "--limit", "2") == 0
    _, third_report = output_files(third_out)
    assert third_report["calls"] == {"searchFestival2": 1}
    assert (third_report["db"]["inserted"], third_report["db"]["updated"]) == (0, 0)


@pytest.mark.db
def test_I10_collect_list_error_records_failed_job(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path.endswith("/searchFestival2")
        return fixture_response("error_key.txt")

    assert run_collector(tmp_path, handler, "--db") == 1
    records, report = output_files(tmp_path)
    assert not records
    assert report["db"]["status"] == "failed"
    with db_engine.connect() as connection:
        status, ended_at, scanned, error = connection.execute(text(
            "SELECT status, ended_at, scanned, error FROM ingestion_jobs"
        )).one()
    assert (status, scanned, error) == ("failed", 0, report["errors"])
    assert ended_at is not None


@pytest.mark.parametrize(
    ("version", "previous", "refetch", "expected"),
    [
        (VERSION, StoredFestival(VERSION, "cached", {}, has_source_texts=False), True, True),
        (VERSION - timedelta(seconds=1), StoredFestival(VERSION, "cached", {}, has_source_texts=False), True, True),
        (None, StoredFestival(VERSION, "cached", {}, has_source_texts=False), True, True),
        (VERSION, StoredFestival(VERSION, "cached", {}, has_source_texts=True), True, False),
        (VERSION + timedelta(seconds=1), StoredFestival(VERSION, "cached", {}, has_source_texts=True), True, True),
        (VERSION, StoredFestival(VERSION, "cached", {}, has_source_texts=False), False, False),
        (VERSION, StoredFestival(VERSION, "cached", {}, has_source_texts=True), False, False),
    ],
)
def test_refetch_missing_texts_should_fetch_details(
    version: datetime | None, previous: StoredFestival, refetch: bool, expected: bool,
) -> None:
    assert collect.should_fetch_details(version, previous, refetch_missing_texts=refetch) is expected


def test_refetch_missing_texts_fetches_only_missing_and_counts_calls() -> None:
    payload = listing()
    items = payload["response"]["body"]["items"]["item"][:2]
    previous: dict[str, StoredFestival] = {}
    for index, item in enumerate(items):
        record = normalize_festival(item, today=TODAY, details_requested=False)
        details = dict.fromkeys(DETAIL_FIELDS, "기존 상세")
        # 첫 번째 축제는 원문 없음, 두 번째 축제는 원문 있음 (둘 다 modifiedtime 동일)
        previous[record.source_item_id] = StoredFestival(
            record.source_updated_at, "cached", details, has_source_texts=(index == 1),
        )

    # 옵션 끄면 지금과 같음: 상세 호출 0회
    stats_off: Counter[str] = Counter()
    errors_off: list[ErrorEntry] = []
    with httpx2.Client(transport=httpx2.MockTransport(mock_responses(payload))) as http_client:
        with TourApiClient(http_client) as client:
            collect._normalize_items(
                client, items, TODAY, False, Counter(), errors_off, previous,
                refetch_missing_texts=False, stats=stats_off,
            )
            assert client.calls == {}
    assert not errors_off
    assert stats_off["refetched_for_missing_texts"] == 0

    # 옵션 켜면 원문 없는 1건만 detailCommon2·detailIntro2 호출
    stats_on: Counter[str] = Counter()
    errors_on: list[ErrorEntry] = []
    with httpx2.Client(transport=httpx2.MockTransport(mock_responses(payload))) as http_client:
        with TourApiClient(http_client) as client:
            first, second = collect._normalize_items(
                client, items, TODAY, False, Counter(), errors_on, previous,
                refetch_missing_texts=True, stats=stats_on,
            )
            assert client.calls == {"detailCommon2": 1, "detailIntro2": 1}
    assert not errors_on
    assert stats_on["refetched_for_missing_texts"] == 1
    assert first.source_texts  # 상세를 다시 받아 원문 채워짐
    assert second.source_texts == {}  # 원문이 이미 있어 재요청 안 함


def test_refetch_missing_texts_respects_quota_and_clears_texts_on_partial_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = listing()
    items = payload["response"]["body"]["items"]["item"][:2]
    previous = {
        item["contentid"]: StoredFestival(
            normalize_festival(item, today=TODAY, details_requested=False).source_updated_at,
            "cached",
            dict.fromkeys(DETAIL_FIELDS, "기존 상세"),
            has_source_texts=False,
        )
        for item in items
    }

    # 한도 1건으로 제한 시 1건만 다시 받고 나머지는 detail_skipped_quota
    monkeypatch.setattr(collect, "DETAIL_CALL_LIMIT", 1)
    issues: Counter[str] = Counter()
    stats: Counter[str] = Counter()
    errors: list[ErrorEntry] = []
    with httpx2.Client(transport=httpx2.MockTransport(mock_responses(payload))) as http_client:
        with TourApiClient(http_client) as client:
            collect._normalize_items(
                client, items, TODAY, False, issues, errors, previous,
                refetch_missing_texts=True, stats=stats,
            )
            assert client.calls == {"detailCommon2": 1, "detailIntro2": 1}
    assert stats["refetched_for_missing_texts"] == 1
    assert issues["detail_skipped_quota"] == 1

    # detailCommon2는 성공하고 detailIntro2가 실패하면 부분 원문을 저장하지 않고 비운다
    monkeypatch.setattr(collect, "DETAIL_CALL_LIMIT", 900)
    target = items[0]

    def partial_fail(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/detailIntro2"):
            return httpx2.Response(503)
        return fixture_response(f"common_{target['contentid']}.json")

    partial_errors: list[ErrorEntry] = []
    with httpx2.Client(transport=httpx2.MockTransport(partial_fail)) as http_client:
        with TourApiClient(http_client) as client:
            [record] = collect._normalize_items(
                client, [target], TODAY, False, Counter(), partial_errors,
                {target["contentid"]: previous[target["contentid"]]},
                refetch_missing_texts=True, stats=Counter(),
            )
    assert [err["stage"] for err in partial_errors] == ["detailIntro2"]
    assert record.source_texts == {}
    assert record.raw_checksum == "cached"


@pytest.mark.parametrize(
    ("extra_args", "error_fragment"),
    [
        (["--db", "--no-detail", "--refetch-missing-texts"], "--no-detail"),
        (["--refetch-missing-texts"], "--db"),
    ],
)
def test_refetch_missing_texts_cli_rejects_invalid_option_combinations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra_args: list[str], error_fragment: str,
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        collect.main(["--since", "2026-01-01", "--out", str(tmp_path), *extra_args])
    assert exc_info.value.code == 2
    assert error_fragment in capsys.readouterr().err


def test_refetch_missing_texts_collection_options_rejects_invalid_combinations() -> None:
    with pytest.raises(ValueError, match="--no-detail"):
        collect.CollectionOptions(since=TODAY, db=True, no_detail=True, refetch_missing_texts=True)
    with pytest.raises(ValueError, match="--db"):
        collect.CollectionOptions(since=TODAY, db=False, refetch_missing_texts=True)


@pytest.mark.db
def test_refetch_missing_texts_db_backfills_only_missing_tourapi_texts(
    db_engine: Engine, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    payload = listing()
    handler = mock_responses(payload)

    # 초기 2건 수집 (둘 다 festival_source_texts에 tourapi 원문이 채워짐)
    assert run_collector(tmp_path / "initial", handler, "--db", "--limit", "2") == 0
    with db_engine.begin() as conn:
        ids = dict(conn.execute(text(
            "SELECT source_item_id, festival_id FROM festival_sources WHERE source_id = 'tourapi'"
        )).all())
        missing_cid = payload["response"]["body"]["items"]["item"][0]["contentid"]
        present_cid = payload["response"]["body"]["items"]["item"][1]["contentid"]
        missing_fid = ids[missing_cid]
        present_fid = ids[present_cid]
        # 첫 번째 축제의 TourAPI 원문만 비운다 (030 이전 기존 DB 상태 모사)
        conn.execute(text(
            "DELETE FROM festival_source_texts WHERE festival_id = :fid AND source_id = 'tourapi'"
        ), {"fid": missing_fid})
        # 서울 원문이 있어도 TourAPI 원문이 없으면 다시 받아야 한다
        conn.execute(text("""
            INSERT INTO data_sources (source_id, name, provider_org, scope, is_realtime, refresh_s, key_site, status)
            VALUES ('seoul_culture', '서울시 문화행사 정보', '서울특별시', 'seoul_only', false, 86400, 'data.seoul.go.kr', 'verified')
            ON CONFLICT (source_id) DO NOTHING
        """))
        conn.execute(text("""
            INSERT INTO festival_source_texts
                (festival_id, source_id, field, text, raw_checksum, fetched_at, created_at, updated_at)
            VALUES (:fid, 'seoul_culture', 'USE_TRGT', '누구나', 'seoul-chk', now(), now(), now())
        """), {"fid": missing_fid})

    # 1) 옵션 끄면 지금과 같음: 상세 호출 0회, report에 refetched_for_missing_texts 없음
    assert run_collector(tmp_path / "without_flag", handler, "--db", "--limit", "2") == 0
    _, without_report = output_files(tmp_path / "without_flag")
    assert without_report["calls"] == {"searchFestival2": 1}
    assert "refetched_for_missing_texts" not in without_report

    # 2) 옵션 켜면 TourAPI 원문이 비어 있는 1건만 상세 재수집 + 로그·report 기록
    caplog.set_level("INFO", logger="api.ingestion.festivals.collect")
    assert run_collector(
        tmp_path / "with_flag", handler, "--db", "--limit", "2", "--refetch-missing-texts",
    ) == 0
    _, with_report = output_files(tmp_path / "with_flag")
    assert with_report["calls"] == {"searchFestival2": 1, "detailCommon2": 1, "detailIntro2": 1}
    assert with_report["refetched_for_missing_texts"] == 1
    assert "원문 누락 축제 상세 재수집: 1건" in caplog.text

    with db_engine.connect() as conn:
        missing_count = conn.scalar(text("""
            SELECT count(*) FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'tourapi'
        """), {"fid": missing_fid})
        present_count = conn.scalar(text("""
            SELECT count(*) FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'tourapi'
        """), {"fid": present_fid})
        assert missing_count > 0
        assert present_count > 0

    # 3) 같은 옵션으로 재실행하면 이미 원문이 모두 있어 상세 호출 0회
    assert run_collector(
        tmp_path / "repeat_flag", handler, "--db", "--limit", "2", "--refetch-missing-texts",
    ) == 0
    _, repeat_report = output_files(tmp_path / "repeat_flag")
    assert repeat_report["calls"] == {"searchFestival2": 1}
    assert repeat_report["refetched_for_missing_texts"] == 0
