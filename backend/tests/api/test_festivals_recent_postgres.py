import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text

from api.ingestion.festivals.normalize import KST
from api.services.admin_festivals import ADMIN_IMAGE_CREDIT, ADMIN_SOURCE_ID

from .test_festivals_recent import FESTIVALS_PATH, RECENT_PATH

pytestmark = pytest.mark.db


@pytest.fixture
def recent_database(monkeypatch, use_user_db):
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    user_engine = use_user_db(os.environ["TEST_DB_APP_URL"])
    sessions = []

    @event.listens_for(user_engine.sync_engine, "begin")
    def record_session(connection):
        row = connection.execute(text("""
            SELECT current_user, row_security_active('public.festivals'),
                   public.app_current_user(), current_setting('transaction_isolation')
        """)).one()
        sessions.append(tuple(row))

    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    now = datetime.now(timezone.utc)
    today = now.astimezone(KST).date()
    start = today + timedelta(days=2)
    end = today + timedelta(days=4)
    older = now - timedelta(days=2)
    newer = now - timedelta(days=1)
    id_prefix = f"fst_{uuid4().hex[:12]}"

    rows = [
        ("30", "SEOUL", "EV01", "approved", "upcoming", start, end, older),
        ("20", "BUSAN", "EV02", "approved", "upcoming", start, end, older),
        ("10", "SEOUL", "EV03", "approved", "upcoming", None, end, newer),
        ("40", "SEOUL", "EV01", "approved", "cancelled", start, end, now),
        ("50", "SEOUL", "EV01", "approved", "upcoming", today - timedelta(days=3), today - timedelta(days=1), now),
        ("60", "SEOUL", "EV01", "approved", "upcoming", start, end, None),
        ("70", "SEOUL", "EV01", "pending", "upcoming", start, end, now),
        ("80", "SEOUL", "EV01", "hidden", "upcoming", start, end, now),
        ("90", "SEOUL", None, "approved", "upcoming", start, end, now),
    ]
    festivals = [dict(
        festival_id=id_prefix + suffix, region=region, source_class=source_class,
        review_status=review, event_status=status, start_date=starts, end_date=ends, published_at=published_at,
        synced_at=now,
    ) for suffix, region, source_class, review, status, starts, ends, published_at in rows]
    try:
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.festivals (
                    festival_id, title, region_code, category, source_class_level2, review_status,
                    event_status, start_date, end_date, published_at, last_synced_at, thumbnail_url
                ) VALUES (
                    :festival_id, :festival_id, :region, 'festival', :source_class, :review_status,
                    :event_status, :start_date, :end_date, :published_at, :synced_at, 'fixture-thumbnail'
                )
            """), festivals)
            db.execute(text("""
                INSERT INTO public.festival_sources (festival_id, source_id, source_item_id, raw_checksum, fetched_at)
                VALUES (:id, :source, :id, 'fixture', :now)
            """), {"id": id_prefix + "30", "source": ADMIN_SOURCE_ID, "now": now})
        yield id_prefix, newer, sessions
    finally:
        try:
            with engine.begin() as db:
                key = {"ids": [row["festival_id"] for row in festivals]}
                db.execute(text("DELETE FROM public.festival_sources WHERE festival_id = ANY(:ids)"), key)
                db.execute(text("DELETE FROM public.festivals WHERE festival_id = ANY(:ids)"), key)
        finally:
            engine.dispose()


def test_recent_uses_anonymous_rls_and_catalog_card_fields(client, recent_database):
    prefix, newer, sessions = recent_database
    response = client.get(RECENT_PATH)

    assert response.status_code == 200
    assert "X-Mock" not in response.headers
    body = response.json()
    assert (body["total"], body["page"], body["page_size"], body["is_mock"]) == (3, 1, 20, False)
    items = body["items"]
    assert [item["festival_id"] for item in items] == [prefix + "10", prefix + "20", prefix + "30"]
    assert items[0]["event_status"] == "needs_review"
    assert items[0]["published_at"] == newer.astimezone(KST).isoformat()
    assert items[1]["published_at"] == items[2]["published_at"]
    assert items[2]["source"] == "admin" and items[2]["image_credit"] == ADMIN_IMAGE_CREDIT
    assert sessions == [("noldaga_app", True, None, "repeatable read")]

    listing = client.get(FESTIVALS_PATH)
    assert listing.status_code == 200
    cards = {item["festival_id"]: item for item in listing.json()["items"]}
    for item in items:
        assert {key: value for key, value in item.items() if key != "published_at"} == cards[item["festival_id"]]

    for page, expected in [(1, items[0:1]), (2, items[2:3]), (3, [])]:
        response = client.get(RECENT_PATH, params={"region": "SEOUL", "page": page, "page_size": 1})
        assert response.status_code == 200 and "X-Mock" not in response.headers
        assert response.json() == {"items": expected, "total": 2, "page": page, "page_size": 1, "is_mock": False}

    invalid = client.get(RECENT_PATH, params={"page_size": 51})
    assert invalid.status_code == 422 and "X-Mock" not in invalid.headers
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
