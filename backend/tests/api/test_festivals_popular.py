import os
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text

from api.mocks.admin_festivals import mock_festival_store
from api.routers.festivals import catalog
from api.schemas.festivals import FestivalListItem
from api.services import festival_store

POPULAR_PATH = "/api/v1/festivals/popular"


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz):
        return cls(2026, 12, 8, 15, 30, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture(autouse=True)
def frozen_catalog(monkeypatch):
    monkeypatch.setenv("FESTIVAL_DATA", "mock")
    monkeypatch.setenv("AUTH_PROVIDER", "mock")
    monkeypatch.setattr(catalog, "datetime", FrozenDateTime)
    monkeypatch.setattr(festival_store, "datetime", FrozenDateTime)


@pytest.fixture
def mock_catalog():
    today = date(2026, 12, 9)
    for number, start, end, changes in [
        (1, -2, 0, {"published_at": datetime(2026, 12, 1, tzinfo=timezone.utc)}),
        (2, -2, -1, {}),
        (3, -1, 2, {}),
        (4, 0, 1, {"event_status": "cancelled"}),
        (5, 1, 2, {"region_code": "SEOUL"}),
        (6, 0, 0, {"published_at": None}),
    ]:
        mock_festival_store._apply_changes(f"fst_{number:06}", {
            "start_date": today + timedelta(days=start), "end_date": today + timedelta(days=end), **changes,
        })


@pytest.mark.parametrize(("likes", "expected"), [
    ({}, [1, 3, 5]),
    ({1: 20, 3: 20, 5: 30, 2: 99, 4: 99, 6: 99}, [5, 1, 3]),
    ({3: 20, 5: 30}, [5, 3, 1]),
])
def test_mock_popular_order_and_response(client, mock_catalog, monkeypatch, likes, expected):
    monkeypatch.setattr(catalog, "_mock_visitkorea_likes", lambda: {
        f"fst_{number:06}": count for number, count in likes.items()
    })
    monkeypatch.setattr(catalog, "_mock_engagement_7d", lambda: {"fst_000003": (100, 50)})

    response = client.get(POPULAR_PATH)
    assert response.status_code == 200
    assert response.headers["X-Mock"] == "true"
    body = response.json()
    assert set(body) == {"items", "window", "total", "page", "page_size", "fallback", "is_mock"}
    assert (body["window"], body["fallback"], body["total"], body["page"], body["page_size"], body["is_mock"]) == (
        "7d", None, 3, 1, 20, True,
    )
    items = body["items"]
    assert [item["festival_id"] for item in items] == [f"fst_{number:06}" for number in expected]
    assert all(set(item) == set(FestivalListItem.model_fields) | {"views_7d", "favorites_7d"} for item in items)
    engagement = {item["festival_id"]: (item["views_7d"], item["favorites_7d"]) for item in items}
    assert engagement == {"fst_000001": (0, 0), "fst_000003": (100, 50), "fst_000005": (0, 0)}


def test_mock_popular_region_and_pagination(client, mock_catalog, monkeypatch):
    monkeypatch.setattr(catalog, "_mock_visitkorea_likes", lambda: {"fst_000005": 10})
    for page, expected in [(1, ["fst_000005"]), (2, ["fst_000001"]), (3, [])]:
        response = client.get(POPULAR_PATH, params={"region": "SEOUL", "page": page, "page_size": 1})
        assert response.status_code == 200
        body = response.json()
        assert (body["fallback"], body["total"], body["page"], body["page_size"]) == (None, 2, page, 1)
        assert [item["festival_id"] for item in body["items"]] == expected


@pytest.mark.parametrize("params", [
    {"region": "INVALID"}, {"page": 0}, {"page": "invalid"}, {"page_size": 0}, {"page_size": 51},
])
def test_popular_validates_query(client, params):
    response = client.get(POPULAR_PATH, params=params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.db
@pytest.mark.parametrize("has_round", [False, True])
def test_postgres_popular_latest_round_and_stable_pages(client, monkeypatch, use_user_db, has_round):
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    user_engine = use_user_db(os.environ["TEST_DB_APP_URL"])
    sessions = []

    @event.listens_for(user_engine.sync_engine, "begin")
    def record_session(db):
        sessions.append(tuple(db.execute(text("""
            SELECT current_user, row_security_active('public.festival_trends')
        """)).one()))

    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    now = FrozenDateTime.now(timezone.utc)
    today = date(2026, 12, 9)
    prefix = "fst_" + uuid4().hex[:12]
    festivals = [
        # ID, 제목, 지역, 분류, 시작/종료 오프셋, 공개 상태, 저장 상태
        ("01", "나 축제", "SEOUL", "EV01", -2, 0, True, "ongoing"),
        ("02", "가 축제", "SEOUL", "EV01", -1, 0, True, "ongoing"),
        ("03", "가 축제", "SEOUL", "EV01", -1, 0, True, "ongoing"),
        ("04", "더 늦게 끝나는 축제", "SEOUL", "EV01", -1, 2, True, "ongoing"),
        ("05", "가 공연", "SEOUL", "EV02", 1, 2, True, "upcoming"),
        ("06", "나 행사", "BUSAN", "EV03", 3, 4, True, "upcoming"),
        ("07", "종료", "SEOUL", "EV01", -3, -1, True, "ended"),
        ("08", "취소", "SEOUL", "EV01", 0, 1, True, "cancelled"),
        ("09", "미게시", "SEOUL", "EV01", 0, 1, False, "ongoing"),
        ("10", "일정 미정", "SEOUL", "EV01", None, None, True, "needs_review"),
        ("11", "다 공연", "SEOUL", "EV02", 2, 4, True, "upcoming"),
    ]
    ids = {"ids": [prefix + row[0] for row in festivals]}
    try:
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.festivals
                    (festival_id, title, region_code, category, source_class_level2, review_status,
                     event_status, start_date, end_date, published_at, last_synced_at)
                VALUES (:id, :title, :region, 'festival', :class, 'approved',
                        :status, :start, :end, :published, :now)
            """), [{
                "id": prefix + suffix, "title": title, "region": region, "class": source_class, "status": status,
                "start": today + timedelta(days=start) if start is not None else None,
                "end": today + timedelta(days=end) if end is not None else None,
                "published": now - timedelta(minutes=30 - int(suffix)) if published else None, "now": now,
            } for suffix, title, region, source_class, start, end, published, status in festivals])
            db.execute(text("""
                INSERT INTO public.festival_engagement_daily (festival_id, day, detail_views, favorites_added)
                VALUES (:id, :today, 200, 50), (:id, :old_day, 300, 100), (:id, :boundary, 1, 2)
            """), {"id": prefix + "01", "today": today, "old_day": today - timedelta(days=7),
                   "boundary": today - timedelta(days=6)})
            if has_round:
                db.execute(text("""
                    INSERT INTO public.data_sources (source_id, name, scope, is_realtime)
                    VALUES ('trend_visitkorea', '시험 구석구석', 'national', false)
                    ON CONFLICT (source_id) DO NOTHING
                """))
                db.execute(text("""
                    INSERT INTO public.festival_trends
                        (source_id, crawled_at, raw_title, mention_count, festival_id, match_status)
                    VALUES ('trend_visitkorea', :round, :title, :likes, :id, 'matched')
                """), [
                    {"id": prefix + suffix, "title": prefix + suffix, "round": now, "likes": likes}
                    for suffix, likes in [("01", 20), ("02", 20), ("03", 20), ("04", 20), ("05", 30),
                                           ("06", 30), ("07", 100), ("08", 100), ("09", 100), ("11", 30)]
                ] + [{"id": prefix + "01", "title": prefix + "extra", "round": now, "likes": 10},
                     {"id": prefix + "10", "title": prefix + "10", "round": now, "likes": 100},
                     {"id": prefix + "04", "title": prefix + "04", "round": now - timedelta(days=1), "likes": 200}])
                db.execute(text("""
                    INSERT INTO public.festival_trends
                        (source_id, crawled_at, raw_title, mention_count, festival_id, match_status)
                    VALUES ('trend_visitkorea', :old, :title, 300, :id, 'matched')
                """), {"old": now - timedelta(days=1), "title": prefix + "missing", "id": prefix + "03"})
                # 같은 최신 회차의 한 축제에 여러 연결 행이 있어도 카드 한 장만 반환한다.
                db.execute(text("DELETE FROM public.festival_trends WHERE raw_title = :title AND crawled_at = :now"),
                           {"title": prefix + "03", "now": now})

        all_ids = ["05", "11", "06", "02", "01", "04", "03"] if has_round else [
            "02", "03", "01", "04", "05", "11", "06",
        ]
        for region, expected in [("ALL", all_ids), ("SEOUL", [suffix for suffix in all_ids if suffix != "06"])]:
            actual = []
            for page in range(1, 6):
                response = client.get(POPULAR_PATH, params={"region": region, "page": page, "page_size": 2})
                assert response.status_code == 200
                body = response.json()
                assert (body["fallback"], body["total"], body["window"], body["is_mock"]) == (
                    None, len(expected), "7d", False,
                )
                actual += [row["festival_id"] for row in body["items"]]
                for row in body["items"]:
                    if row["festival_id"] == prefix + "01":
                        assert (row["views_7d"], row["favorites_7d"]) == (201, 52)
                if page == 5:
                    assert not body["items"]
            assert actual == [prefix + suffix for suffix in expected]
        assert sessions == [("noldaga_app", True)] * 10
    finally:
        with engine.begin() as db:
            db.execute(text("DELETE FROM public.festival_trends WHERE festival_id = ANY(:ids)"), ids)
            db.execute(text("DELETE FROM public.festival_engagement_daily WHERE festival_id = ANY(:ids)"), ids)
            db.execute(text("DELETE FROM public.festivals WHERE festival_id = ANY(:ids)"), ids)
        engine.dispose()
