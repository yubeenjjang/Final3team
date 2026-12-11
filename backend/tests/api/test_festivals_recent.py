from datetime import date, datetime, timedelta, timezone

import pytest

from api.mocks.admin_festivals import mock_festival_store
from api.routers.festivals import catalog
from api.schemas.festivals import FestivalListItem

FESTIVALS_PATH = "/api/v1/festivals"
RECENT_PATH = f"{FESTIVALS_PATH}/recent"


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz):
        return cls(2026, 12, 8, 15, 30, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setenv("AUTH_PROVIDER", "mock")


@pytest.fixture
def recent_festivals(monkeypatch):
    monkeypatch.setattr(catalog, "datetime", FrozenDateTime)
    mock_festival_store._apply_changes("fst_000001", {
        "published_at": datetime(2026, 12, 1, 12, tzinfo=timezone.utc),
    })
    mock_festival_store._apply_changes("fst_000002", {"end_date": date(2026, 12, 8)})
    mock_festival_store._apply_changes("fst_000003", {"end_date": date(2026, 12, 9)})
    mock_festival_store._apply_changes("fst_000004", {
        "start_date": date(2026, 12, 9), "end_date": date(2026, 12, 12), "event_status": "cancelled",
    })
    mock_festival_store._apply_changes("fst_000005", {"region_code": "SEOUL"})
    # 동률인 축제에서 저장 순서와 ID 순서를 다르게 만든다.
    stored = mock_festival_store.catalog
    stored["fst_000003"] = stored.pop("fst_000003")


def test_recent_route_returns_cards_in_publication_order(client, recent_festivals):
    response = client.get(RECENT_PATH)

    assert response.status_code == 200
    assert response.headers["X-Mock"] == "true"
    body = response.json()
    assert set(body) == {"items", "total", "page", "page_size", "is_mock"}
    assert (body["total"], body["page"], body["page_size"], body["is_mock"]) == (4, 1, 20, True)
    items = body["items"]
    assert [item["festival_id"] for item in items] == ["fst_000001", "fst_000003", "fst_000005", "fst_000006"]
    assert [item["event_status"] for item in items] == ["ongoing", "ongoing", "upcoming", "needs_review"]
    assert items[0]["published_at"] == "2026-12-01T21:00:00+09:00"
    assert {item["published_at"] for item in items[1:]} == {"2026-11-22T09:00:00+09:00"}
    assert all(set(item) == set(FestivalListItem.model_fields) | {"published_at"} for item in items)
    assert all(datetime.fromisoformat(item["published_at"]).utcoffset() == timedelta(hours=9) for item in items)


def test_recent_region_filter_and_page_totals(client, recent_festivals):
    for page, expected in [(1, ["fst_000001"]), (2, ["fst_000005"]), (3, [])]:
        response = client.get(RECENT_PATH, params={"region": "SEOUL", "page": page, "page_size": 1})
        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["page"], body["page_size"]) == (2, page, 1)
        assert [item["festival_id"] for item in body["items"]] == expected


@pytest.mark.parametrize("params", [
    {"region": "INVALID"}, {"page": 0}, {"page": "invalid"}, {"page_size": 0}, {"page_size": 51},
])
def test_recent_validates_query(client, params):
    response = client.get(RECENT_PATH, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_catalog_and_recommended_routes_still_resolve(client):
    listing = client.get(FESTIVALS_PATH)
    detail = client.get(f"{FESTIVALS_PATH}/fst_000001")
    recommended = client.get(f"{FESTIVALS_PATH}/recommended")

    assert listing.status_code == detail.status_code == recommended.status_code == 200
    assert listing.json()["total"] == 6
    assert detail.json()["festival_id"] == "fst_000001"
    assert recommended.json()["fallback"] == "all_festivals"
    assert recommended.headers["Cache-Control"] == "private, no-store"
