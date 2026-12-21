from datetime import date, datetime, timezone

import pytest

from api.deps import _authenticated_session
from api.main import app
from api.routers.festivals import recommendations

RECOMMENDED_PATH = "/api/v1/festivals/recommended"


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setenv("AUTH_PROVIDER", "mock")


@pytest.mark.parametrize("params", [
    {"region": "INVALID"},
    {"date_from": "2026-13-01"},
    {"date_to": "2026/12/01"},
    {"date_from": "2026-12-10", "date_to": "2026-12-09"},
    {"date_from": "2026-01-01", "date_to": "2027-01-03"},  # > 366 days
    {"page": 0},
    {"page_size": 51},
])
def test_recommended_validates_region_and_date_filters(client, params):
    response = client.get(RECOMMENDED_PATH, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return self._rows


class _CapturingDB:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.calls.append((sql, dict(params or {})))
        return _FakeResult(self.rows)


def test_recommended_applies_region_and_date_overlap_before_pagination(client, monkeypatch):
    db = _CapturingDB([
        {
            "festival_id": "fst_000010",
            "name": "서울 야간 축제",
            "region_code": "SEOUL",
            "venue_name": "광화문",
            "lat": 37.57,
            "lng": 126.97,
            "start_date": date(2026, 12, 10),
            "end_date": date(2026, 12, 15),
            "event_status": "upcoming",
            "thumbnail_url": None,
            "image_url": None,
            "last_synced_at": datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc),
            "score": None,
            "applied_tags": ["couple_photo"],
            "reasons": ["야간 포토존 운영"],
            "is_admin_source": False,
            "total": 3,
        },
    ])

    async def _override_auth():
        return ("usr_test", db)

    app.dependency_overrides[_authenticated_session] = _override_auth
    try:
        response = client.get(
            RECOMMENDED_PATH,
            params={
                "scenarios": "couple_photo",
                "region": "SEOUL",
                "date_from": "2026-12-12",
                "date_to": "2026-12-20",
                "page": 2,
                "page_size": 1,
            },
        )
    finally:
        app.dependency_overrides.pop(_authenticated_session, None)

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["page"], body["page_size"], body["fallback"]) == (3, 2, 1, None)
    assert [item["festival_id"] for item in body["items"]] == ["fst_000010"]

    assert len(db.calls) == 1
    sql, params = db.calls[0]
    assert params["region"] == "SEOUL"
    assert params["date_from"] == date(2026, 12, 12)
    assert params["date_to"] == date(2026, 12, 20)
    assert params["offset"] == 1
    assert params["limit"] == 1
    # Verify region and date overlap filters appear in WHERE before ORDER BY / OFFSET / LIMIT
    where_pos = sql.index("WHERE f.review_status='approved'")
    order_pos = sql.index("ORDER BY", where_pos)
    where_clause = sql[where_pos:order_pos]
    assert "f.region_code = :region" in where_clause
    assert "f.end_date >= CAST(:date_from AS date)" in where_clause
    assert "f.start_date <= CAST(:date_to AS date)" in where_clause
