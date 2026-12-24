import os
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool

from api.ingestion.festivals.normalize import KST
from api.mocks.store import festivals
from api.routers.festivals import catalog
from api.services import festival_store

_FESTIVALS = "/api/v1/festivals"
_LIST_FIELDS = {
    "festival_id", "name", "region_code", "venue_name", "lat", "lng", "start_date",
    "end_date", "event_status", "thumbnail_url", "image_url", "image_credit", "source", "last_synced_at",
}
_DETAIL_FIELDS = {
    "address", "overview", "fee_text", "homepage_url", "image_copyright",
    "source_ref", "is_mock",
}
_ROWS = (
    (
        "fst_000001", "광화문 겨울빛 축제", "SEOUL", "광화문광장", 37.5759, 126.9768,
        "2026-11-20", "2026-12-31", "ongoing", "Type3", "무료",
    ),
    (
        "fst_000002", "한강 겨울 별빛 축제", "SEOUL", "여의도 한강공원", 37.5284, 126.9327,
        "2026-12-05", "2026-12-07", "upcoming", "Type1", None,
    ),
    (
        "fst_000003", "부산 빛 축제", "BUSAN", "광복로 일대", 35.1003, 129.0337,
        "2026-11-15", "2026-11-30", "ongoing", "Type3", "무료",
    ),
    (
        "fst_000004", "해운대 모래 축제", "BUSAN", "해운대해수욕장", 35.1587, 129.1604,
        "2026-06-01", "2026-06-03", "ended", "Type3", None,
    ),
    (
        "fst_000005", "평창 송어 축제", "GANGWON", "오대천 일원", 37.5640, 128.3846,
        "2026-12-26", "2027-01-25", "upcoming", None, None,
    ),
    (
        "fst_000006", "장소 미정 축제", "GYEONGGI", None, None, None,
        None, None, "needs_review", None, None,
    ),
)


def _detail(client: TestClient, festival_id: str) -> dict[str, Any]:
    response = client.get(f"{_FESTIVALS}/{festival_id}")
    assert response.status_code == 200
    detail = response.json()
    assert detail["is_mock"] is True
    return detail


def _list(client: TestClient, query: str = "") -> dict[str, Any]:
    response = client.get(f"{_FESTIVALS}{query}")
    assert response.status_code == 200
    body = response.json()
    assert body["is_mock"] is True
    assert set(body) == {"items", "total", "page", "page_size", "is_mock"}
    assert all(set(item) == _LIST_FIELDS for item in body["items"])
    return body


def _ids(body: dict[str, Any]) -> list[str]:
    return [item["festival_id"] for item in body["items"]]


@pytest.mark.parametrize(("provider", "status"), [("mock", 200), ("db", 401)])
def test_recommendations_route_keeps_personalized_responses_private(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, provider: str, status: int,
) -> None:
    monkeypatch.setenv("AUTH_PROVIDER", provider)

    response = client.get(f"{_FESTIVALS}/recommended")

    assert response.status_code == status
    assert response.headers["Cache-Control"] == "private, no-store"
    if provider == "mock":
        assert response.headers["X-Mock"] == "true"
        assert response.json()["fallback"] == "all_festivals"
    else:
        assert "X-Mock" not in response.headers


def test_R6_all_mock_festivals_match_seed_data(client: TestClient) -> None:
    items = {item["festival_id"]: item for item in _list(client)["items"]}
    assert set(items) == {row[0] for row in _ROWS}
    for row in _ROWS:
        festival_id, name, region, venue, lat, lng, start, end, status, kind, fee = row
        image_path = f"https://tong.visitkorea.or.kr/cms/resource/mock/{festival_id}"
        credit = "한국관광공사" if kind else None
        expected_item = {
            "festival_id": festival_id,
            "name": name,
            "region_code": region,
            "venue_name": venue,
            "lat": lat,
            "lng": lng,
            "start_date": start,
            "end_date": end,
            "event_status": status,
            "thumbnail_url": f"{image_path}_2.jpg" if kind else None,
            "image_url": f"{image_path}_1.jpg" if kind else None,
            "image_credit": credit,
            "source": "tourapi",
            "last_synced_at": "2026-11-22T09:00:00+09:00",
        }
        assert items[festival_id] == expected_item
        assert _detail(client, festival_id) == {
            **expected_item,
            "address": f"{venue} 일대" if venue else None,
            "overview": f"{name} 소개(모의)",
            "fee_text": fee,
            "homepage_url": None,
            "image_copyright": (
                {"type": kind, "credit": credit, "modify_allowed": kind == "Type1"}
                if kind else None
            ),
            "source_ref": festival_id.removeprefix("fst_"),
            "is_mock": True,
        }


def test_R7_list_defaults_and_sorts(client: TestClient) -> None:
    body = _list(client)
    assert body["total"] == 6
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert _ids(body) == [
        "fst_000004", "fst_000003", "fst_000001", "fst_000002", "fst_000005", "fst_000006",
    ]
    assert _ids(_list(client, "?sort=-start_date")) == [
        "fst_000005", "fst_000002", "fst_000001", "fst_000003", "fst_000004", "fst_000006",
    ]
    assert _ids(_list(client, "?sort=name")) == [
        "fst_000003", "fst_000001", "fst_000002", "fst_000005", "fst_000004", "fst_000006",
    ]


def test_R7_region_and_status_filters(client: TestClient) -> None:
    seoul = _list(client, "?region=SEOUL")
    assert seoul["total"] == 2
    assert _ids(seoul) == ["fst_000001", "fst_000002"]
    assert _ids(_list(client, "?region=BUSAN&status=ongoing")) == ["fst_000003"]
    assert _ids(_list(client, "?status=cancelled")) == []


def test_R7_date_filters_use_inclusive_overlap(client: TestClient) -> None:
    assert _ids(_list(client, "?date_from=2026-12-01&date_to=2026-12-10")) == [
        "fst_000001", "fst_000002",
    ]
    assert _ids(_list(client, "?date_to=2026-06-01")) == ["fst_000004"]
    assert _ids(_list(client, "?date_from=2027-01-25")) == ["fst_000005"]
    assert _list(client, "?date_from=2026-01-01&date_to=2027-01-02")["total"] == 5


def test_R7_searches_names_and_venues(client: TestClient) -> None:
    assert _ids(_list(client, "?q=별빛")) == ["fst_000002"]
    assert _ids(_list(client, "?q=여의도")) == ["fst_000002"]
    assert _ids(_list(client, "?q=별빛축제")) == ["fst_000002"]


def test_search_regions_match_agent_aliases() -> None:
    from agents.festival_agent import _REGION_NAMES

    assert festival_store.SEARCH_REGION_CODES == {
        name: code for code, names in _REGION_NAMES.items() if code != "ALL" for name in names
    }


@pytest.fixture(params=["mock", pytest.param("db", marks=pytest.mark.db)])
def search_catalog(request, monkeypatch, use_user_db):
    now = datetime.now(KST)
    today = now.date()
    id_prefix = f"fst_{uuid4().hex[:12]}"
    rows = [
        ("가람 등불 행사", "GANGWON", "강원 산책로", "ongoing", -1, 2),
        ("가을 들판 빛 축제", "GANGWON", "솔밭 공원", "ongoing", -2, 2),
        ("가을 들판 빛 축제", "GANGWON", None, "ongoing", -3, 2),
        ("나비빛", "GANGWON", None, "ongoing", -4, 1),
        ("가을빛", "GANGWON", None, "upcoming", 3, 4),
        ("겨울빛", "GANGWON", None, "ended", -6, -5),
        ("가을 취소 행사", "GANGWON", None, "cancelled", 1, 2),
        ("가을빛 미정", "GANGWON", None, "needs_review", None, None),
        ("서울 빛 축제", "SEOUL", None, "ongoing", -5, 2),
        ("남산 별 축제", "SEOUL", None, "upcoming", 2, 4),
        ("강원 교류 행사", "BUSAN", None, "ongoing", -7, 2),
        ("하늘빛", "GANGWON", None, "ended", -9, -2),
        ("하늘 취소 행사", "GANGWON", None, "cancelled", -8, 0),
        ("종료일 미정 행사", "GANGWON", None, "needs_review", -10, None),
    ]
    items = [
        dict(
            festival_id=f"{id_prefix}{index:02d}", name=name, region_code=region, venue_name=venue,
            event_status=status,
            start_date=today + timedelta(days=start) if start is not None else None,
            end_date=today + timedelta(days=end) if end is not None else None,
        )
        for index, (name, region, venue, status, start, end) in enumerate(rows, 1)
    ]
    items.reverse()  # 동명 축제의 입력 순서와 ID 순서를 다르게 둔다.
    if request.param == "mock":
        seed = festivals["fst_000001"]
        monkeypatch.setattr(catalog, "public_mock_festivals", lambda: [seed.model_copy(update=item) for item in items])
        yield True, id_prefix
        return

    monkeypatch.setenv("FESTIVAL_DATA", "db")
    user_engine = use_user_db(os.environ["TEST_DB_APP_URL"])

    @event.listens_for(user_engine.sync_engine, "begin")
    def isolate_search_rows(connection):
        # 같은 DB의 다른 시험 데이터와 섞이지 않게 하면서 앱 역할로 공개 테이블을 조회한다.
        connection.exec_driver_sql(f"""
            CREATE TEMP VIEW festivals AS
            SELECT * FROM public.festivals WHERE starts_with(festival_id, '{id_prefix}')
        """)

    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    try:
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.festivals (
                    festival_id, title, region_code, venue_name, category, source_class_level2,
                    review_status, event_status, start_date, end_date, published_at
                ) VALUES (
                    :festival_id, :name, :region_code, :venue_name, 'festival', 'EV01',
                    'approved', :event_status, :start_date, :end_date, :published_at
                )
            """), [{**item, "published_at": now} for item in items])
        yield False, id_prefix
    finally:
        try:
            with engine.begin() as db:
                db.execute(text("DELETE FROM public.festivals WHERE festival_id = ANY(:ids)"),
                           {"ids": [item["festival_id"] for item in items]})
        finally:
            engine.dispose()


@pytest.fixture
def search(client, search_catalog):
    is_mock, id_prefix = search_catalog

    def get(expected_ids, *, total=None, **params):
        response = client.get(_FESTIVALS, params=params)
        assert response.status_code == 200
        body = response.json()
        assert body["is_mock"] is is_mock
        assert body["total"] == (len(expected_ids) if total is None else total)
        assert _ids(body) == [f"{id_prefix}{index:02d}" for index in expected_ids]

    return get


def test_search_region_aliases_match_text_or_region_once(search) -> None:
    search([4, 1, 2, 3, 11, 5, 12, 6, 14, 13, 7, 8], q="강원")
    for alias in ("강원도", "강원특별자치도", " 강원 특별\t자치도 "):
        search([4, 1, 2, 3, 5, 12, 6, 14, 13, 7, 8], q=alias)
    search([1, 11], q="강")
    for keyword in ("강원특별", "전국", "전체"):
        search([], q=keyword)
    search([9, 10], q="서울")


def test_search_preserves_filters_and_compact_text_matching(search) -> None:
    search([4, 1, 2, 3, 12, 6], q="강원", status="ongoing,ended", region="GANGWON")
    search([11], q="강원", region="BUSAN")
    search([], q="강원도", region="BUSAN")
    search([2, 3], q="가을들판빛축제")
    search([2], q="솔밭공원")
    search([5], q="강원도", date_from=(datetime.now(KST).date() + timedelta(days=3)).isoformat())


def test_search_sorts_by_status_then_date_then_korean_name_and_id(search) -> None:
    search([4, 1, 2, 3, 11, 9, 10, 5, 12, 6, 14, 13, 7, 8], sort="name")
    for sort in ("start_date", "-start_date", "name"):
        search([4, 2, 3, 9, 5, 12, 6, 8], q="빛", sort=sort)


def test_search_pages_preserve_date_order_without_missing_or_duplicate_ids(search) -> None:
    # 날짜와 이름이 같은 2번·3번을 서로 다른 페이지에 둔다.
    for page, ids in enumerate(([4, 1, 2], [3, 11, 5], [12, 6, 14], [13, 7, 8], []), 1):
        search(ids, q="강원", page=page, page_size=3, total=12)


def test_date_orders_without_search_keep_the_existing_order(search) -> None:
    search([14, 12, 13, 11, 6, 9, 4, 3, 2, 1, 7, 10, 5, 8])
    search([5, 10, 7, 1, 2, 3, 4, 9, 6, 11, 13, 12, 14, 8], sort="-start_date")


def test_R7_list_paginates_after_filtering_and_sorting(client: TestClient) -> None:
    body = _list(client, "?page_size=2&page=3")
    assert len(body["items"]) == 2
    assert _ids(body) == ["fst_000005", "fst_000006"]
    assert body["total"] == 6
    assert body["page"] == 3
    assert body["page_size"] == 2
    assert _ids(_list(client, "?region=SEOUL&sort=-start_date&page_size=1")) == [
        "fst_000002",
    ]


def test_R7_invalid_filters_return_422(client: TestClient) -> None:
    for query, field in (
        ("region=MARS", "region"),
        ("date_from=2026-12-10&date_to=2026-12-01", "date_from"),
        ("date_from=2026-01-01&date_to=2027-01-03", "date_to"),
        ("date_from=2026-2-03", "date_from"),
        ("date_to=2026-02-30", "date_to"),
        ("page_size=101", "page_size"),
        ("page=0", "page"),
        ("q=", "q"),
        ("q=" + "a" * 51, "q"),
        ("status=needs_review", "status"),
        ("sort=unknown", "sort"),
    ):
        response = client.get(f"{_FESTIVALS}?{query}")
        assert response.status_code == 422, query
        error = response.json()["error"]
        assert error["code"] == "VALIDATION_ERROR"
        assert field in error["message"]


def test_R8_details_follow_image_rules(client: TestClient) -> None:
    type3 = _detail(client, "fst_000001")
    assert set(type3) == _LIST_FIELDS | _DETAIL_FIELDS
    assert type3["image_copyright"]["type"] == "Type3"
    assert type3["image_copyright"]["modify_allowed"] is False
    assert type3["image_credit"] == "한국관광공사"
    type1 = _detail(client, "fst_000002")
    assert type1["image_copyright"]["type"] == "Type1"
    assert type1["image_copyright"]["modify_allowed"] is True
    without_image = _detail(client, "fst_000005")
    for field in ("image_url", "thumbnail_url", "image_credit", "image_copyright"):
        assert without_image[field] is None


def test_R8_missing_and_malformed_festival_ids(client: TestClient) -> None:
    absent = client.get(f"{_FESTIVALS}/fst_999999")
    assert absent.status_code == 404
    assert absent.json()["error"]["code"] == "FESTIVAL_NOT_FOUND"
    invalid = client.get(f"{_FESTIVALS}/abc")
    assert invalid.status_code == 422
    error = invalid.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert "festival_id" in error["message"]


def test_I20_mock_catalog_filters_categories(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for index, category in enumerate(("performance", "event", "unknown"), start=7):
        festival_id = f"fst_{index:06d}"
        monkeypatch.setitem(festivals, festival_id, festivals["fst_000001"].model_copy(
            update={"festival_id": festival_id, "category": category, "name": "분류 시험"},
        ))
        assert client.get(f"{_FESTIVALS}/{festival_id}").status_code == (404 if category == "unknown" else 200)
    assert _list(client)["total"] == 8
    assert _ids(_list(client, "?q=분류+시험")) == ["fst_000007", "fst_000008"]


def test_I20_catalog_filters_without_relying_on_rls(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, use_sqlite_user_session,
) -> None:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def register_test_collation(db, _):
        # SQLite는 공개 조건만 검증하고 실제 가나다순은 PostgreSQL 시험에서 확인한다.
        db.create_collation("ko-x-icu", lambda left, right: (left > right) - (left < right))

    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("""
                CREATE TABLE festivals (festival_id TEXT, title TEXT, region_code TEXT, venue_name TEXT,
                    latitude REAL, longitude REAL, start_date TEXT, end_date TEXT, event_status TEXT,
                    thumbnail_url TEXT, image_url TEXT, last_synced_at TEXT, address TEXT, summary TEXT,
                    admission_fee_text TEXT, official_url TEXT, image_copyright_type TEXT,
                    category TEXT, source_class_level2 TEXT, review_status TEXT, published_at TEXT)
            """)
            connection.exec_driver_sql("""
                CREATE TABLE festival_sources (festival_id TEXT, source_id TEXT, source_item_id TEXT)
            """)
            connection.exec_driver_sql("""
                INSERT INTO festivals (festival_id, title, region_code, category, source_class_level2,
                                       review_status, published_at)
                VALUES ('fst_T20001', '축제', 'SEOUL', 'festival', 'EV01', 'approved', '2026-11-24'),
                       ('fst_T20002', '공연', 'SEOUL', 'festival', 'EV02', 'approved', '2026-11-24'),
                       ('fst_T20003', '행사', 'SEOUL', 'event', 'EV03', 'approved', '2026-11-24'),
                       ('fst_T20004', '무안 YD 페스티벌', 'JEONNAM', 'festival', NULL, 'approved', '2026-11-24'),
                       ('fst_T20005', '다른 분류', 'SEOUL', 'festival', 'EV99', 'approved', '2026-11-24'),
                       ('fst_T20006', '보류 공연', 'SEOUL', 'performance', 'EV02', 'pending', '2026-11-24'),
                       ('fst_T20007', '미게시 행사', 'SEOUL', 'event', 'EV03', 'approved', NULL),
                       ('fst_T20008', '숨김 공연', 'SEOUL', 'performance', 'EV02', 'hidden', '2026-11-24')
            """)
        monkeypatch.setenv("FESTIVAL_DATA", "db")
        checkout = use_sqlite_user_session(festival_store, engine)
        listing = client.get(_FESTIVALS).json()
        checkout.assert_awaited_once_with(execution_options={"isolation_level": "REPEATABLE READ"})
        assert listing["total"] == 3
        assert _ids(listing) == ["fst_T20001", "fst_T20002", "fst_T20003"]
        search = client.get(_FESTIVALS, params={"q": "공연"})
        assert search.status_code == 200
        assert _ids(search.json()) == ["fst_T20002"]
        for festival_id in ("fst_T20002", "fst_T20003"):
            assert client.get(f"{_FESTIVALS}/{festival_id}").status_code == 200
        assert (listing["items"][0]["lat"], listing["items"][0]["lng"]) == (None, None)
        detail = client.get(f"{_FESTIVALS}/fst_T20001")
        assert detail.status_code == 200
        assert (detail.json()["lat"], detail.json()["lng"]) == (None, None)
        route = client.post("/api/v1/routes/return", json={
            "request_id": "fst-t18001-route", "festival_id": "fst_T20001",
            "destination": {"query": "서울역"},
        })
        assert route.status_code == 400
        assert route.json()["error"]["code"] == "FESTIVAL_LOCATION_UNKNOWN"
        monkeypatch.setenv("CROWD_PROVIDER", "real")
        crowd = client.get(f"{_FESTIVALS}/fst_T20001/crowd")
        assert crowd.status_code == 200
        assert crowd.json()["status"] == "unsupported"
        assert crowd.json()["unsupported_reason"] == "missing_coordinates"
        for festival_id in ("fst_T20004", "fst_T20005", "fst_T20006", "fst_T20007", "fst_T20008"):
            missing = client.get(f"{_FESTIVALS}/{festival_id}")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "FESTIVAL_NOT_FOUND"
            assert "X-Mock" not in missing.headers
    finally:
        engine.dispose()
