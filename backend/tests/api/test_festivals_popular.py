from datetime import date, datetime, timezone

import pytest

from api.mocks.admin_festivals import mock_festival_store
from api.routers.festivals import catalog
from api.schemas.festivals import FestivalListItem

POPULAR_PATH = "/api/v1/festivals/popular"


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz):
        return cls(2026, 12, 8, 15, 30, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setenv("AUTH_PROVIDER", "mock")


@pytest.fixture
def popular_festivals(monkeypatch):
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


def test_popular_falls_back_to_recent_when_engagement_below_threshold(client, popular_festivals, monkeypatch):
    monkeypatch.setattr(catalog, "_mock_engagement_7d", lambda: {"fst_000003": (10, 9)})

    response = client.get(POPULAR_PATH)

    assert response.status_code == 200
    assert response.headers["X-Mock"] == "true"
    body = response.json()
    assert set(body) == {"items", "window", "total", "page", "page_size", "fallback", "is_mock"}
    assert (body["window"], body["fallback"], body["total"], body["page"], body["page_size"], body["is_mock"]) == (
        "7d", "recent", 4, 1, 20, True,
    )
    items = body["items"]
    # Fallback follows A41 recent order (published_at DESC, festival_id ASC), including needs_review
    assert [item["festival_id"] for item in items] == ["fst_000001", "fst_000003", "fst_000005", "fst_000006"]
    assert all(set(item) == set(FestivalListItem.model_fields) | {"views_7d", "favorites_7d"} for item in items)
    by_id = {item["festival_id"]: (item["views_7d"], item["favorites_7d"]) for item in items}
    assert by_id["fst_000003"] == (10, 9)
    assert by_id["fst_000001"] == (0, 0)


def test_popular_ranks_by_7d_engagement_and_excludes_needs_review(client, popular_festivals, monkeypatch):
    # Total engagement = 15 + 15 + 5 = 35 (>= 20). Tie between fst_000005 (fav=8) and fst_000003 (fav=5).
    monkeypatch.setattr(catalog, "_mock_engagement_7d", lambda: {
        "fst_000001": (4, 1),
        "fst_000003": (10, 5),
        "fst_000005": (7, 8),
        "fst_000006": (99, 99),  # needs_review must be excluded from popular mode
    })

    response = client.get(POPULAR_PATH)

    assert response.status_code == 200
    body = response.json()
    assert (body["window"], body["fallback"], body["total"]) == ("7d", None, 3)
    assert [item["festival_id"] for item in body["items"]] == ["fst_000005", "fst_000003", "fst_000001"]
    assert [(item["views_7d"], item["favorites_7d"]) for item in body["items"]] == [
        (7, 8), (10, 5), (4, 1),
    ]


def test_popular_region_filter_and_pagination(client, popular_festivals, monkeypatch):
    monkeypatch.setattr(catalog, "_mock_engagement_7d", lambda: {
        "fst_000001": (5, 5),
        "fst_000005": (10, 5),
    })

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
