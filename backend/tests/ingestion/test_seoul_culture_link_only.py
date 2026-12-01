import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import Mock

import httpx2
import pytest
from sqlalchemy import Engine, text

from api.ingestion.festivals.normalize import normalize_festival
from api.ingestion.festivals.store import FestivalStore, JobResult
from api.ingestion.seoul_culture import client as seoul_client, collect
from api.ingestion.seoul_culture.store import LinkedFestival, SeoulCultureJobResult
from api.jobs import locks

from .test_seoul_culture import KEY, NOW, festival_row, source_body, source_rows
from .test_seoul_culture_db import seed_tourapi

SAMPLE_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "recommend"
    / "fixtures"
    / "축제_실제데이터_한국춤_빛초롱.json"
)


def _table_counts(engine: Engine) -> dict[str, int]:
    tables = (
        "festivals",
        "festival_sources",
        "festival_source_texts",
        "festival_change_history",
        "festival_review_queue",
        "ingestion_jobs",
        "data_sources",
    )
    with engine.connect() as db:
        return {name: db.scalar(text(f"SELECT count(*) FROM {name}")) for name in tables}


def _run_collection(engine: Engine, rows: list[dict[str, Any]], *, link_only: bool = False, dry_run: bool = False):
    with httpx2.Client(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=source_body(rows))),
    ) as http:
        return collect.collect_to_db(
            NOW,
            locked_engine=engine,
            http_client=http,
            link_only=link_only,
            dry_run=dry_run,
        )


def _paginated_client(rows: list[dict[str, Any]]) -> httpx2.Client:
    def respond(request: httpx2.Request) -> httpx2.Response:
        start, end = map(int, request.url.raw_path.rsplit(b"/", 2)[-2:])
        return httpx2.Response(200, json=source_body(rows[start - 1 : end], total=len(rows)))

    return httpx2.Client(transport=httpx2.MockTransport(respond))


def _tourapi_listing_from_sample(sample: dict[str, Any]) -> dict[str, Any]:
    common = sample["detailCommon2"]
    intro = sample["detailIntro2"]
    return {
        "contentid": sample["tourapi_contentid"],
        "title": common["title"],
        "addr1": common["addr1"],
        "mapx": common["mapx"],
        "mapy": common["mapy"],
        "eventstartdate": intro["eventstartdate"],
        "eventenddate": intro["eventenddate"],
        "lDongRegnCd": "11",
        "lclsSystm1": "EV",
        "lclsSystm2": "EV01",
        "lclsSystm3": "EV010100",
        "modifiedtime": "20261127090000",
    }


def _seoul_row_from_sample(
    sample_row: dict[str, Any],
    *,
    title: str,
    lat: str,
    lng: str,
    item_id: str,
) -> dict[str, Any]:
    start_str, end_str = sample_row["DATE"].split("~")
    return {
        "CODENAME": sample_row["CODENAME"],
        "TITLE": title,
        "PLACE": sample_row["PLACE"],
        "STRTDATE": f"{start_str} 00:00:00.0",
        "END_DATE": f"{end_str} 00:00:00.0",
        "USE_TRGT": sample_row["USE_TRGT"],
        "THEMECODE": sample_row["THEMECODE"],
        "IS_FREE": sample_row["IS_FREE"],
        "PRO_TIME": sample_row["PRO_TIME"],
        "USE_FEE": "",
        "ORG_LINK": "https://www.moveseoul.kr/",
        "MAIN_IMG": "https://example.invalid/main.jpg",
        "HMPG_ADDR": f"https://culture.seoul.go.kr/culture/culture/cultureEvent/view.do?cultcode={item_id}",
        "LAT": lat,
        "LOT": lng,
    }


# ---------------------------------------------------------------------------
# 오프라인 단위·CLI 시험
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
def test_cli_requires_link_only_flag(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        collect.main(argv)
    assert exc_info.value.code == 2
    assert "--link-only" in capsys.readouterr().err


def test_cli_fails_when_festivals_lock_unavailable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    lock = Mock()
    lock.scalar.return_value = False
    monkeypatch.setattr(collect, "service_db_session", lambda: nullcontext(lock))
    fetch = Mock()
    monkeypatch.setattr(collect, "fetch_events", fetch)

    assert collect.main(["--link-only"]) == 3
    lock.scalar.assert_called_once_with(locks.FESTIVALS)
    fetch.assert_not_called()
    assert "잠금" in capsys.readouterr().err


def test_cli_requires_seoul_open_api_key_regardless_of_enabled_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SEOUL_CULTURE_ENABLED", "false")
    monkeypatch.delenv("SEOUL_OPEN_API_KEY", raising=False)
    lock = Mock()
    lock.scalar.return_value = True
    monkeypatch.setattr(collect, "service_db_session", lambda: nullcontext(lock))
    collect_db = Mock()
    monkeypatch.setattr(collect, "collect_to_db", collect_db)

    assert collect.main(["--link-only"]) == 1
    collect_db.assert_not_called()
    assert "SEOUL_OPEN_API_KEY" in capsys.readouterr().err


def test_cli_runs_even_when_seoul_culture_disabled_and_prints_summary_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SEOUL_CULTURE_ENABLED", "false")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    lock = Mock()
    lock.scalar.return_value = True
    monkeypatch.setattr(collect, "service_db_session", lambda: nullcontext(lock))
    expected = SeoulCultureJobResult(
        job_id="ij_01TEST",
        status="partial",
        scanned=10,
        inserted=0,
        updated=1,
        rejected=4,
        link_only=True,
        linked=1,
        already_linked=2,
        skipped_unlinked=3,
        linked_items=(LinkedFestival("fst_01", "서울빛축제", "900001"),),
        api_pages=2,
    )
    collect_db = Mock(return_value=expected)
    monkeypatch.setattr(collect, "collect_to_db", collect_db)

    assert collect.main(["--link-only"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    summary = json.loads(lines[-1])
    assert summary == {
        "link_only": True,
        "dry_run": False,
        "job_id": "ij_01TEST",
        "status": "partial",
        "scanned": 10,
        "linked": 1,
        "already_linked": 2,
        "skipped_unlinked": 3,
        "rejected": 4,
        "api_pages": 2,
    }
    assert collect_db.call_args.kwargs["link_only"] is True
    assert collect_db.call_args.kwargs["dry_run"] is False


def test_collect_to_db_rejects_dry_run_without_link_only() -> None:
    with pytest.raises(ValueError, match="link_only=True"):
        collect.collect_to_db(NOW, locked_engine=Mock(), link_only=False, dry_run=True)


def test_fetch_events_counts_api_pages_in_stats(monkeypatch: pytest.MonkeyPatch, source_rows: list[dict]) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    monkeypatch.setattr(seoul_client, "PAGE_SIZE", 3)
    stats: dict[str, int] = {}
    with _paginated_client(source_rows) as http:
        rows = seoul_client.fetch_events(http, stats=stats)
    assert len(rows) == len(source_rows)
    assert stats == {"pages": 2}


# ---------------------------------------------------------------------------
# PostgreSQL DB 통합 시험
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_db_link_only_links_matched_and_skips_unlinked_without_quarantine(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, source_rows: list[dict],
) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    # 1) 연결될 TourAPI 축제 1건 (official_url·admission_fee_text 이미 채워져 있어 change_history 증가 없음)
    matched_record = normalize_festival(
        {
            "contentid": "1234501",
            "title": "2027 서울빛축제",
            "lDongRegnCd": "11",
            "lclsSystm2": "EV01",
            "eventstartdate": "20270201",
            "eventenddate": "20270212",
            "mapy": "37.486",
            "mapx": "127.028",
            "modifiedtime": "20261123100000",
            "firstimage": "https://example.invalid/tour-image",
            "firstimage2": "https://example.invalid/tour-thumbnail",
            "cpyrhtDivCd": "Type3",
        },
        {"overview": "TourAPI 소개", "homepage": "https://example.invalid/tour-home"},
        {"usetimefestival": "무료"},
        today=NOW.date(),
    )
    store = FestivalStore(db_engine)
    assert store.finish_job(store.start_job(NOW - timedelta(days=1)), [matched_record], []).inserted == 1
    with db_engine.connect() as db:
        matched_id = db.scalar(text(
            "SELECT festival_id FROM festival_sources WHERE source_id = 'tourapi' AND source_item_id = '1234501'"
        ))

    # 2) duplicate 유발용 TourAPI 후보 2건
    seed_tourapi(db_engine, item_id="1234502", title="2027 중복 후보 축제")
    seed_tourapi(db_engine, item_id="1234503", title="제1회 중복 후보 축제")

    before_festivals = _table_counts(db_engine)["festivals"]
    assert before_festivals == 3

    rows = [
        festival_row(
            source_rows[0],
            item_id="920001",
            TITLE="２０２７ 서울 빛-축제",
            USE_TRGT="누구나",
            THEMECODE="가족",
            IS_FREE="무료",
            PRO_TIME="18:00~22:00",
        ),
        festival_row(source_rows[0], item_id="920002", TITLE="연결 안 되는 새 축제"),  # class_unverified
        festival_row(source_rows[0], item_id="920003", TITLE="중복 후보 축제"),  # duplicate
    ]

    caplog.set_level(logging.INFO, logger="api.ingestion.seoul_culture.store")
    result = _run_collection(db_engine, rows, link_only=True)
    assert isinstance(result, SeoulCultureJobResult)
    assert (result.link_only, result.status, result.scanned, result.inserted, result.updated, result.rejected) == (
        True, "success", 3, 0, 1, 0,
    )
    assert (result.linked, result.already_linked, result.skipped_unlinked, result.api_pages) == (1, 0, 2, 1)
    assert result.linked_items == (LinkedFestival(matched_id, "2027 서울빛축제", "920001"),)
    assert "link_only=True" in caplog.text and "linked=1" in caplog.text and "skipped_unlinked=2" in caplog.text

    with db_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM festivals")) == before_festivals
        assert db.scalar(text("SELECT count(*) FROM festival_review_queue")) == 0
        assert db.scalar(text("SELECT count(*) FROM festival_change_history")) == 0
        assert db.execute(text(
            "SELECT festival_id, source_item_id FROM festival_sources WHERE source_id = 'seoul_culture'"
        )).all() == [(matched_id, "920001")]
        texts = dict(db.execute(text("""
            SELECT field, text FROM festival_source_texts
            WHERE festival_id = :id AND source_id = 'seoul_culture'
        """), {"id": matched_id}).all())
        assert texts == {
            "USE_TRGT": "누구나",
            "THEMECODE": "가족",
            "IS_FREE": "무료",
            "PRO_TIME": "18:00~22:00",
        }
        job_error = db.scalar(text("SELECT error FROM ingestion_jobs WHERE job_id = :id"), {"id": result.job_id})
        assert job_error == {
            "errors": [],
            "link_only": True,
            "linked": 1,
            "already_linked": 0,
            "skipped_unlinked": 2,
        }

    # 같은 입력을 link_only로 다시 돌리면 기존 연결은 already_linked로 집계되고 신규 연결은 0이다.
    repeat = _run_collection(db_engine, rows, link_only=True)
    assert isinstance(repeat, SeoulCultureJobResult)
    assert (repeat.linked, repeat.already_linked, repeat.skipped_unlinked, repeat.inserted, repeat.updated) == (
        0, 1, 2, 0, 0,
    )


@pytest.mark.db
def test_db_link_only_fills_blank_gaps_and_records_only_gap_history(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, source_rows: list[dict],
) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    festival_id, _ = seed_tourapi(db_engine)
    rows = [
        festival_row(source_rows[0], item_id="920101", TITLE="2027 서울빛축제"),
        festival_row(source_rows[0], item_id="920102", TITLE="연결 안 되는 행사"),
    ]
    result = _run_collection(db_engine, rows, link_only=True)
    assert isinstance(result, SeoulCultureJobResult)
    assert (result.linked, result.skipped_unlinked, result.inserted, result.updated) == (1, 1, 0, 1)
    with db_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM festivals")) == 1
        assert db.scalar(text("SELECT count(*) FROM festival_review_queue")) == 0
        assert db.execute(text("""
            SELECT festival_id, field, source_id FROM festival_change_history ORDER BY field
        """)).all() == [
            (festival_id, "admission_fee_text", "seoul_culture"),
            (festival_id, "official_url", "seoul_culture"),
        ]


@pytest.mark.db
def test_db_default_link_only_false_keeps_quarantine_behavior(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, source_rows: list[dict],
) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    seed_tourapi(db_engine, item_id="1234510", title="2027 서울빛축제")
    seed_tourapi(db_engine, item_id="1234511", title="2027 중복 후보 축제")
    seed_tourapi(db_engine, item_id="1234512", title="제1회 중복 후보 축제")
    rows = [
        festival_row(source_rows[0], item_id="920201", TITLE="2027 서울빛축제"),
        festival_row(source_rows[0], item_id="920202", TITLE="연결 안 되는 새 축제"),
        festival_row(source_rows[0], item_id="920203", TITLE="중복 후보 축제"),
    ]

    result = _run_collection(db_engine, rows)
    assert type(result) is JobResult
    assert (result.inserted, result.updated) == (2, 1)
    with db_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM festivals")) == 5
        assert db.execute(text(
            "SELECT reason FROM festival_review_queue ORDER BY reason"
        )).scalars().all() == ["class_unverified", "duplicate"]


@pytest.mark.db
def test_db_link_only_preserves_existing_quarantined_seoul_row(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, source_rows: list[dict],
) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    quarantined_row = festival_row(source_rows[0], item_id="920301", TITLE="이미 격리된 서울 축제")
    first = _run_collection(db_engine, [quarantined_row], link_only=False)
    assert first.inserted == 1

    with db_engine.begin() as db:
        quarantined_id = db.scalar(text(
            "SELECT festival_id FROM festival_sources WHERE source_id = 'seoul_culture' AND source_item_id = '920301'"
        ))
        db.execute(text("UPDATE festival_review_queue SET approval_status = 'rejected' WHERE festival_id = :id"), {
            "id": quarantined_id,
        })

    new_unlinked_row = festival_row(source_rows[0], item_id="920302", TITLE="새 미연결 서울 축제")
    second = _run_collection(db_engine, [quarantined_row, new_unlinked_row], link_only=True)
    assert isinstance(second, SeoulCultureJobResult)
    assert (second.inserted, second.updated, second.linked, second.already_linked, second.skipped_unlinked) == (
        0, 0, 0, 0, 1,
    )

    with db_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM festivals")) == 1
        assert db.execute(text(
            "SELECT festival_id, review_status, published_at FROM festivals WHERE festival_id = :id"
        ), {"id": quarantined_id}).one() == (quarantined_id, "pending", None)
        assert db.execute(text(
            "SELECT festival_id, reason, approval_status FROM festival_review_queue"
        )).all() == [(quarantined_id, "class_unverified", "rejected")]
        assert db.execute(text(
            "SELECT festival_id, source_item_id FROM festival_sources WHERE source_id = 'seoul_culture'"
        )).all() == [(quarantined_id, "920301")]
        assert db.scalar(text("SELECT count(*) FROM festival_source_texts WHERE source_id = 'seoul_culture'")) == 0
        assert db.scalar(text("SELECT count(*) FROM festival_change_history")) == 0


@pytest.mark.db
def test_db_cli_dry_run_makes_zero_db_changes_and_outputs_candidates_and_summary(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source_rows: list[dict],
) -> None:
    monkeypatch.setenv("SEOUL_CULTURE_ENABLED", "false")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    monkeypatch.setattr(seoul_client, "PAGE_SIZE", 1)
    festival_id, _ = seed_tourapi(db_engine)

    before_counts = _table_counts(db_engine)
    rows = [
        festival_row(source_rows[0], item_id="920401", TITLE="2027 서울빛축제"),
        festival_row(source_rows[0], item_id="920402", TITLE="연결 안 되는 행사"),
    ]
    with _paginated_client(rows) as http:
        exit_code = collect.main(["--link-only", "--dry-run"], http_client=http)
    assert exit_code == 0

    output_lines = capsys.readouterr().out.strip().splitlines()
    assert any("연결 예정 축제: 1건" in line for line in output_lines[:-1])
    assert any(festival_id in line and "2027 서울빛축제" in line and "920401" in line for line in output_lines[:-1])
    summary = json.loads(output_lines[-1])
    assert summary == {
        "link_only": True,
        "dry_run": True,
        "job_id": None,
        "status": "success",
        "scanned": 2,
        "linked": 1,
        "already_linked": 0,
        "skipped_unlinked": 1,
        "rejected": 0,
        "api_pages": 2,
    }

    assert _table_counts(db_engine) == before_counts
    with db_engine.connect() as db:
        assert db.execute(text(
            "SELECT official_url, admission_fee_text FROM festivals WHERE festival_id = :id"
        ), {"id": festival_id}).one() == (None, None)


@pytest.mark.db
def test_db_cli_real_lock_contention_returns_error(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    locked, release = Event(), Event()

    def hold_lock() -> None:
        with db_engine.begin() as connection:
            assert connection.scalar(locks.FESTIVALS) is True
            locked.set()
            assert release.wait(timeout=10)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(hold_lock)
        try:
            assert locked.wait(timeout=10)
            assert collect.main(["--link-only"]) == 3
            assert "잠금" in capsys.readouterr().err
        finally:
            release.set()
        future.result(timeout=10)


@pytest.mark.db
def test_db_fixture_korean_dance_link_only_connects_and_saves_use_trgt(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SEOUL_CULTURE_ENABLED", "false")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    samples = json.loads(SAMPLE_FIXTURE.read_text(encoding="utf-8"))
    dance = samples["서울한국춤페스티벌"]
    lantern = samples["서울빛초롱축제"]
    dance_rec = normalize_festival(
        _tourapi_listing_from_sample(dance), dance["detailCommon2"], dance["detailIntro2"], today=NOW.date(),
    )
    lantern_rec = normalize_festival(
        _tourapi_listing_from_sample(lantern), lantern["detailCommon2"], lantern["detailIntro2"], today=NOW.date(),
    )

    store = FestivalStore(db_engine)
    assert store.finish_job(store.start_job(NOW), [dance_rec, lantern_rec], []).inserted == 2
    with db_engine.connect() as db:
        dance_id = db.scalar(text("""
            SELECT festival_id FROM festival_sources
            WHERE source_id = 'tourapi' AND source_item_id = :cid
        """), {"cid": dance["tourapi_contentid"]})
        assert dance_id is not None

    seoul_sample = dance["seoul_culturalEventInfo"][0]
    matched_seoul = _seoul_row_from_sample(
        seoul_sample,
        title=seoul_sample["TITLE"],  # "2026 서울 한국춤 페스티벌"
        lat="37.5594",
        lng="126.9946",
        item_id="920501",
    )
    unlinked_seoul = _seoul_row_from_sample(
        seoul_sample,
        title="2026 연결되지 않는 서울 축제",
        lat="37.5000",
        lng="127.0000",
        item_id="920502",
    )

    with httpx2.Client(
        transport=httpx2.MockTransport(
            lambda _: httpx2.Response(200, json=source_body([matched_seoul, unlinked_seoul])),
        ),
    ) as http:
        assert collect.main(["--link-only"], http_client=http) == 0

    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["link_only"] is True
    assert summary["dry_run"] is False
    assert (summary["scanned"], summary["linked"], summary["already_linked"], summary["skipped_unlinked"]) == (
        2, 1, 0, 1,
    )
    assert (summary["rejected"], summary["api_pages"]) == (0, 1)

    with db_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM festivals")) == 2
        assert db.scalar(text("SELECT count(*) FROM festival_review_queue")) == 0
        assert db.scalar(text("SELECT count(*) FROM festival_change_history")) == 0
        assert db.execute(text(
            "SELECT festival_id, source_item_id FROM festival_sources WHERE source_id = 'seoul_culture'"
        )).all() == [(dance_id, "920501")]
        seoul_texts = dict(db.execute(text("""
            SELECT field, text FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'seoul_culture'
        """), {"fid": dance_id}).all())
        assert seoul_texts == {
            "USE_TRGT": "누구나",
            "THEMECODE": "기타",
            "IS_FREE": "무료",
            "PRO_TIME": "11:00~20:30",
        }
