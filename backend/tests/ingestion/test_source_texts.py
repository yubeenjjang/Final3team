import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, create_engine, text

from api.ingestion.festivals.normalize import (
    KST,
    TOURAPI_SOURCE_TEXT_FIELDS,
    extract_tourapi_source_texts,
    normalize_festival,
)
from api.ingestion.festivals.store import FestivalStore, sync_source_texts
from api.ingestion.seoul_culture import collect as seoul_collect
from api.ingestion.seoul_culture.normalize import SEOUL_SOURCE_TEXT_FIELDS, normalize_event

from .test_seoul_culture import KEY, source_body

SAMPLE_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "recommend"
    / "fixtures"
    / "축제_실제데이터_한국춤_빛초롱.json"
)
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=KST)


@pytest.fixture
def sample_festivals() -> dict[str, Any]:
    return json.loads(SAMPLE_FIXTURE.read_text(encoding="utf-8"))


def _tourapi_listing(sample: dict[str, Any]) -> dict[str, Any]:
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


def _seoul_row(
    sample_row: dict[str, Any],
    *,
    title: str,
    lat: str,
    lng: str,
    item_id: str = "910001",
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


def test_normalize_extracts_tourapi_source_texts_from_real_fixtures(
    sample_festivals: dict[str, Any],
) -> None:
    dance = sample_festivals["서울한국춤페스티벌"]
    dance_record = normalize_festival(
        _tourapi_listing(dance), dance["detailCommon2"], dance["detailIntro2"], today=NOW.date(),
    )
    assert set(dance_record.source_texts) == set(TOURAPI_SOURCE_TEXT_FIELDS)
    assert dance_record.source_texts["overview"] == dance["detailCommon2"]["overview"].strip()
    assert dance_record.source_texts["program"] == dance["detailIntro2"]["program"].strip()
    assert dance_record.source_texts["playtime"] == "11:00~20:30"
    assert dance_record.source_texts["usetimefestival"] == "무료"
    assert dance_record.source_texts["eventplace"] == "서울남산국악당, 남산골한옥마을 천우각 일대"
    assert dance_record.source_texts["subevent"] is None
    assert dance_record.source_texts["agelimit"] is None
    assert dance_record.source_texts["bookingplace"] is None

    lantern = sample_festivals["서울빛초롱축제"]
    lantern_record = normalize_festival(
        _tourapi_listing(lantern), lantern["detailCommon2"], lantern["detailIntro2"], today=NOW.date(),
    )
    assert lantern_record.source_texts["overview"] == lantern["detailCommon2"]["overview"].strip()
    assert lantern_record.source_texts["program"] == lantern["detailIntro2"]["program"].strip()
    assert lantern_record.source_texts["playtime"] == "18:00~23:00"
    assert lantern_record.source_texts["usetimefestival"] == "무료"
    assert lantern_record.source_texts["eventplace"] == "청계천(청계광장 ~ 삼일교)"
    assert lantern_record.source_texts["subevent"] is None
    assert lantern_record.source_texts["agelimit"] is None
    assert lantern_record.source_texts["bookingplace"] is None


def test_source_texts_strip_html_without_truncating_and_skip_when_no_detail() -> None:
    long_overview = "가" * 2500 + "<br/><b>끝</b> &amp; 원문"
    texts = extract_tourapi_source_texts(
        {"overview": long_overview},
        {"program": "  <p>체험<br>안내</p> ", "subevent": " <b> </b> ", "playtime": ""},
    )
    assert texts["overview"] == "가" * 2500 + "\n끝 & 원문"
    assert len(texts["overview"]) > 2000
    assert texts["program"] == "체험\n안내"
    assert texts["subevent"] is None
    assert texts["playtime"] is None
    assert extract_tourapi_source_texts(None, None) == {}


def test_normalize_seoul_event_extracts_source_texts(sample_festivals: dict[str, Any]) -> None:
    dance = sample_festivals["서울한국춤페스티벌"]
    row = _seoul_row(
        dance["seoul_culturalEventInfo"][0],
        title="서울한국춤페스티벌",
        lat=dance["detailCommon2"]["mapy"],
        lng=dance["detailCommon2"]["mapx"],
    )
    event, _, reason = normalize_event(row, date(2026, 11, 27))
    assert reason is None and event is not None
    assert set(event.source_texts) == set(SEOUL_SOURCE_TEXT_FIELDS)
    assert event.source_texts == {
        "USE_TRGT": "누구나",
        "THEMECODE": "기타",
        "IS_FREE": "무료",
        "PRO_TIME": "11:00~20:30",
    }

    blank_row = {**row, "USE_TRGT": "   ", "PRO_TIME": "<b> </b>"}
    blank_event, _, _ = normalize_event(blank_row, date(2026, 11, 27))
    assert blank_event is not None
    assert blank_event.source_texts["USE_TRGT"] is None
    assert blank_event.source_texts["PRO_TIME"] is None


def test_sync_source_texts_upserts_only_changed_and_deletes_blank(
    sample_festivals: dict[str, Any],
) -> None:
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE festival_source_texts (
                text_id INTEGER PRIMARY KEY AUTOINCREMENT,
                festival_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                field TEXT NOT NULL,
                text TEXT NOT NULL,
                raw_checksum TEXT NOT NULL,
                fetched_at TIMESTAMP NOT NULL,
                created_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP NOT NULL,
                UNIQUE (festival_id, source_id, field)
            )
        """))
        dance = sample_festivals["서울한국춤페스티벌"]
        first_texts = extract_tourapi_source_texts(dance["detailCommon2"], dance["detailIntro2"])
        t1 = datetime(2026, 11, 27, 10, 0, tzinfo=KST)
        assert sync_source_texts(conn, "fst_DANCE01", "tourapi", first_texts, "chk1", t1) is True

        saved = dict(conn.execute(text(
            "SELECT field, text FROM festival_source_texts WHERE festival_id = 'fst_DANCE01'"
        )).all())
        assert set(saved) == {"overview", "program", "playtime", "usetimefestival", "eventplace"}
        assert saved["playtime"] == "11:00~20:30"

        # 같은 원문이면 갱신하지 않는다.
        t2 = t1 + timedelta(hours=1)
        assert sync_source_texts(conn, "fst_DANCE01", "tourapi", first_texts, "chk2", t2) is False
        timestamps = dict(conn.execute(text(
            "SELECT field, updated_at FROM festival_source_texts WHERE festival_id = 'fst_DANCE01'"
        )).all())
        assert all(str(ts).startswith("2026-11-27 10:00:00") for ts in timestamps.values())

        # playtime만 바뀌고 usetimefestival이 빈 값이 되면 playtime만 갱신 + usetimefestival 삭제
        updated_texts = {**first_texts, "playtime": "10:00~20:00", "usetimefestival": None}
        t3 = t1 + timedelta(hours=2)
        assert sync_source_texts(conn, "fst_DANCE01", "tourapi", updated_texts, "chk3", t3) is True
        after = {
            row[0]: (row[1], str(row[2]))
            for row in conn.execute(text(
                "SELECT field, text, updated_at FROM festival_source_texts WHERE festival_id = 'fst_DANCE01'"
            )).all()
        }
        assert "usetimefestival" not in after
        assert after["playtime"][0] == "10:00~20:00"
        assert after["playtime"][1].startswith("2026-11-27 12:00:00")
        assert after["overview"][1].startswith("2026-11-27 10:00:00")
    engine.dispose()


@pytest.mark.db
def test_db_tourapi_and_seoul_source_texts_sync_and_unlinked_skip(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, sample_festivals: dict[str, Any],
) -> None:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    dance = sample_festivals["서울한국춤페스티벌"]
    lantern = sample_festivals["서울빛초롱축제"]
    dance_rec = normalize_festival(
        _tourapi_listing(dance), dance["detailCommon2"], dance["detailIntro2"], today=NOW.date(),
    )
    lantern_rec = normalize_festival(
        _tourapi_listing(lantern), lantern["detailCommon2"], lantern["detailIntro2"], today=NOW.date(),
    )

    store = FestivalStore(db_engine)
    assert store.finish_job(store.start_job(NOW), [dance_rec, lantern_rec], []).inserted == 2

    with db_engine.connect() as db:
        ids = dict(db.execute(text(
            "SELECT source_item_id, festival_id FROM festival_sources WHERE source_id = 'tourapi'"
        )).all())
        dance_id = ids[dance["tourapi_contentid"]]
        lantern_id = ids[lantern["tourapi_contentid"]]

        dance_rows = dict(db.execute(text("""
            SELECT field, text FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'tourapi'
        """), {"fid": dance_id}).all())
        assert set(dance_rows) == {"overview", "program", "playtime", "usetimefestival", "eventplace"}
        assert dance_rows["playtime"] == "11:00~20:30"

        lantern_rows = dict(db.execute(text("""
            SELECT field, text FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'tourapi'
        """), {"fid": lantern_id}).all())
        assert set(lantern_rows) == {"overview", "program", "playtime", "usetimefestival", "eventplace"}
        assert lantern_rows["playtime"] == "18:00~23:00"
        initial_times = dict(db.execute(text("""
            SELECT field, updated_at FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'tourapi'
        """), {"fid": dance_id}).all())

    # TourAPI 재수집: playtime 변경 + eventplace 빈 값 → 바뀐 필드만 갱신, 빈 필드는 삭제
    changed_intro = {**dance["detailIntro2"], "playtime": "10:30~20:30", "eventplace": ""}
    changed_listing = {**_tourapi_listing(dance), "modifiedtime": "20261127100000"}
    changed_rec = normalize_festival(
        changed_listing, dance["detailCommon2"], changed_intro, today=NOW.date(),
    )
    later = NOW + timedelta(hours=1)
    assert store.finish_job(store.start_job(later), [changed_rec], []).updated == 1

    with db_engine.connect() as db:
        after_rows = {
            row[0]: (row[1], row[2])
            for row in db.execute(text("""
                SELECT field, text, updated_at FROM festival_source_texts
                WHERE festival_id = :fid AND source_id = 'tourapi'
            """), {"fid": dance_id}).all()
        }
        assert "eventplace" not in after_rows
        assert after_rows["playtime"][0] == "10:30~20:30"
        assert after_rows["playtime"][1] > initial_times["playtime"]
        assert after_rows["overview"][1] == initial_times["overview"]

    # 서울 문화행사: 한국춤은 1건 연결 → 4개 필드 저장, 미연결 축제는 저장 안 함
    matched_seoul = _seoul_row(
        dance["seoul_culturalEventInfo"][0],
        title="서울한국춤페스티벌",
        lat=dance["detailCommon2"]["mapy"],
        lng=dance["detailCommon2"]["mapx"],
        item_id="910001",
    )
    unlinked_seoul = _seoul_row(
        dance["seoul_culturalEventInfo"][0],
        title="연결되지 않는 서울 축제",
        lat="37.5000",
        lng="127.0000",
        item_id="910002",
    )
    with httpx2.Client(
        transport=httpx2.MockTransport(
            lambda _: httpx2.Response(200, json=source_body([matched_seoul, unlinked_seoul]))
        )
    ) as http:
        seoul_collect.collect_to_db(later, locked_engine=db_engine, http_client=http)

    with db_engine.connect() as db:
        seoul_dance = dict(db.execute(text("""
            SELECT field, text FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'seoul_culture'
        """), {"fid": dance_id}).all())
        assert seoul_dance == {
            "USE_TRGT": "누구나",
            "THEMECODE": "기타",
            "IS_FREE": "무료",
            "PRO_TIME": "11:00~20:30",
        }
        # 미연결 격리 축제와 빛초롱에는 seoul_culture 원문이 저장되지 않는다.
        total_seoul_festivals = db.execute(text("""
            SELECT DISTINCT festival_id FROM festival_source_texts WHERE source_id = 'seoul_culture'
        """)).scalars().all()
        assert total_seoul_festivals == [dance_id]


@pytest.mark.db
def test_db_fixture_korean_dance_matches_seoul_title_with_year_and_saves_use_trgt(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch, sample_festivals: dict[str, Any],
) -> None:
    """실제 fixture 제목('2026 서울 한국춤 페스티벌' ↔ '서울한국춤페스티벌')이 연결되고 USE_TRGT가 저장된다."""
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", KEY)
    dance = sample_festivals["서울한국춤페스티벌"]
    dance_rec = normalize_festival(
        _tourapi_listing(dance), dance["detailCommon2"], dance["detailIntro2"], today=NOW.date(),
    )
    store = FestivalStore(db_engine)
    assert store.finish_job(store.start_job(NOW), [dance_rec], []).inserted == 1

    with db_engine.connect() as db:
        dance_id = db.scalar(text("""
            SELECT festival_id FROM festival_sources
            WHERE source_id = 'tourapi' AND source_item_id = :cid
        """), {"cid": dance["tourapi_contentid"]})
        assert dance_id is not None

    # 서울 행은 fixture의 TITLE('2026 서울 한국춤 페스티벌')·DATE·PLACE를 그대로 쓰고,
    # LAT/LOT은 TourAPI 좌표(37.5595422700, 126.9947387353) 근처 500m 이내 값을 사용한다.
    seoul_sample = dance["seoul_culturalEventInfo"][0]
    seoul_row = _seoul_row(
        seoul_sample,
        title=seoul_sample["TITLE"],
        lat="37.5594",
        lng="126.9946",
        item_id="910099",
    )
    with httpx2.Client(
        transport=httpx2.MockTransport(
            lambda _: httpx2.Response(200, json=source_body([seoul_row]))
        )
    ) as http:
        result = seoul_collect.collect_to_db(NOW, locked_engine=db_engine, http_client=http)
    assert (result.inserted, result.updated) == (0, 1)

    with db_engine.connect() as db:
        linked_id = db.scalar(text("""
            SELECT festival_id FROM festival_sources
            WHERE source_id = 'seoul_culture' AND source_item_id = '910099'
        """))
        assert linked_id == dance_id
        assert db.scalar(text("SELECT count(*) FROM festivals")) == 1
        seoul_texts = dict(db.execute(text("""
            SELECT field, text FROM festival_source_texts
            WHERE festival_id = :fid AND source_id = 'seoul_culture'
        """), {"fid": dance_id}).all())
        assert seoul_texts["USE_TRGT"] == "누구나"
        assert seoul_texts["THEMECODE"] == "기타"
        assert seoul_texts["IS_FREE"] == "무료"
        assert seoul_texts["PRO_TIME"] == "11:00~20:30"
