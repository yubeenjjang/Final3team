import hashlib
import re
from datetime import date, datetime, timezone

import pytest

from api.mocks.admin_festivals import mock_festival_store
from api.routers.festivals import catalog
from api.schemas.festivals import FestivalListItem

FESTIVALS_PATH = "/api/v1/festivals"
DISCOVER_PATH = f"{FESTIVALS_PATH}/discover"
SEED = "Explore_2026-12-09"


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz):
        return cls(2026, 12, 8, 15, 30, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setenv("AUTH_PROVIDER", "mock")


@pytest.fixture
def discover_festivals(monkeypatch):
    monkeypatch.setattr(catalog, "datetime", FrozenDateTime)
    mock_festival_store._apply_changes("fst_000002", {"end_date": date(2026, 12, 8)})
    mock_festival_store._apply_changes("fst_000003", {"end_date": date(2026, 12, 9)})
    mock_festival_store._apply_changes("fst_000004", {
        "start_date": date(2026, 12, 9), "end_date": date(2026, 12, 12), "event_status": "cancelled",
    })
    mock_festival_store._apply_changes("fst_000005", {"region_code": "SEOUL"})


def discover(client, **params):
    response = client.get(DISCOVER_PATH, params=params)
    assert response.status_code == 200
    return response.json()


def test_discover_returns_public_cards_and_mock_header(client, discover_festivals):
    response = client.get(DISCOVER_PATH, params={"seed": SEED})

    assert response.status_code == 200
    assert response.headers["X-Mock"] == "true"
    body = response.json()
    assert set(body) == {"items", "seed", "total", "page", "page_size", "is_mock"}
    assert (body["seed"], body["total"], body["page"], body["page_size"], body["is_mock"]) == (SEED, 4, 1, 20, True)
    assert all(set(item) == set(FestivalListItem.model_fields) for item in body["items"])
    assert {item["festival_id"]: item["event_status"] for item in body["items"]} == {
        "fst_000001": "ongoing", "fst_000003": "ongoing", "fst_000005": "upcoming", "fst_000006": "needs_review",
    }


def test_discover_excludes_unpublished_and_unapproved(client, discover_festivals):
    mock_festival_store._apply_changes("fst_000001", {"published_at": None})
    mock_festival_store._apply_changes("fst_000005", {"review_status": "pending"})

    body = discover(client, seed=SEED)

    assert body["total"] == 2
    assert {item["festival_id"] for item in body["items"]} == {"fst_000003", "fst_000006"}


def test_discover_seed_determines_card_order(client, discover_festivals):
    body = discover(client, seed=SEED)
    ids = [item["festival_id"] for item in body["items"]]
    assert ids == sorted(ids, key=lambda festival_id: (
        hashlib.md5(f"{SEED}:{festival_id}".encode("utf-8"), usedforsecurity=False).hexdigest(), festival_id,
    ))
    assert discover(client, seed=SEED) == body
    assert discover(client, seed="Explore-other")["items"] != body["items"]


def test_discover_pages_reconstruct_order_and_filter_region(client, discover_festivals):
    full = discover(client, seed=SEED)
    first = discover(client, seed=SEED, page=1, page_size=2)
    second = discover(client, seed=SEED, page=2, page_size=2)
    assert first["items"] + second["items"] == full["items"]
    assert (first["page"], second["page"], second["page_size"], second["total"]) == (1, 2, 2, 4)

    seoul = [item for item in full["items"] if item["region_code"] == "SEOUL"]
    for page, expected in [(1, seoul[:1]), (2, seoul[1:]), (3, [])]:
        result = discover(client, seed=SEED, region="SEOUL", page=page, page_size=1)
        assert result == {"items": expected, "seed": SEED, "total": 2, "page": page, "page_size": 1, "is_mock": True}


def test_discover_generated_seed_uses_kst_and_can_be_replayed(client, discover_festivals):
    body = discover(client)

    assert re.fullmatch(r"20261209-[0-9a-f]{8}", body["seed"])
    assert discover(client, seed=body["seed"]) == body


def test_discover_accepts_maximum_seed_length(client):
    seed = "Ab0_" * 15 + "-123"

    assert discover(client, seed=seed)["seed"] == seed


@pytest.mark.parametrize("params", [
    {"seed": "a" * 65}, {"seed": "a b"}, {"seed": "한글"}, {"seed": "a;b"},
    {"seed": "abc\n"}, {"seed": ""}, {"region": "INVALID"},
    {"page": 0}, {"page": "invalid"}, {"page_size": 0}, {"page_size": 51},
])
def test_discover_validates_query(client, params):
    response = client.get(DISCOVER_PATH, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_discover_and_existing_festival_routes_resolve(client, discover_festivals):
    assert discover(client, seed=SEED)["seed"] == SEED
    listing = client.get(FESTIVALS_PATH)
    recent = client.get(f"{FESTIVALS_PATH}/recent")
    recommended = client.get(f"{FESTIVALS_PATH}/recommended")
    detail = client.get(f"{FESTIVALS_PATH}/fst_000001")

    assert listing.status_code == recent.status_code == recommended.status_code == detail.status_code == 200
    assert listing.json()["total"] == 6
    assert recent.json()["items"][0]["published_at"]
    assert recommended.json()["fallback"] == "all_festivals"
    assert recommended.headers["Cache-Control"] == "private, no-store"
    assert detail.json()["festival_id"] == "fst_000001"
