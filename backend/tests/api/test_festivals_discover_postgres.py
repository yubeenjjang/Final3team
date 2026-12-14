import hashlib

import pytest

from .test_festivals_discover import DISCOVER_PATH, FESTIVALS_PATH, SEED
from .test_festivals_recent_postgres import recent_database

pytestmark = pytest.mark.db


def discover(client, **params):
    response = client.get(DISCOVER_PATH, params={"seed": SEED, **params})

    assert response.status_code == 200
    assert "X-Mock" not in response.headers
    return response.json()


def test_discover_uses_anonymous_rls_and_orders_public_a02_cards_by_seed(client, recent_database):
    prefix, _, sessions = recent_database
    body = discover(client)

    public_ids = [prefix + suffix for suffix in ("10", "20", "30")]
    expected_ids = sorted(public_ids, key=lambda festival_id: (
        hashlib.md5(f"{SEED}:{festival_id}".encode("utf-8"), usedforsecurity=False).hexdigest(), festival_id,
    ))
    assert [item["festival_id"] for item in body["items"]] == expected_ids
    assert (body["seed"], body["total"], body["page"], body["page_size"], body["is_mock"]) == (SEED, 3, 1, 20, False)
    assert sessions == [("noldaga_app", True, None, "repeatable read")]
    assert discover(client) == body

    listing = client.get(FESTIVALS_PATH)
    assert listing.status_code == 200
    cards = {item["festival_id"]: item for item in listing.json()["items"]}
    assert body["items"] == [cards[festival_id] for festival_id in expected_ids]
    assert cards[prefix + "10"]["event_status"] == "needs_review"


def test_discover_preserves_order_across_pages_and_regions(client, recent_database):
    full = discover(client)
    first = discover(client, page=1, page_size=2)
    second = discover(client, page=2, page_size=2)
    assert first["items"] + second["items"] == full["items"]
    assert (first["page"], second["page"], second["page_size"], second["total"]) == (1, 2, 2, 3)

    seoul = [item for item in full["items"] if item["region_code"] == "SEOUL"]
    assert len(seoul) == 2
    for page, expected in [(1, seoul[:1]), (2, seoul[1:]), (3, [])]:
        body = discover(client, region="SEOUL", page=page, page_size=1)
        assert body == {"items": expected, "seed": SEED, "total": 2, "page": page, "page_size": 1, "is_mock": False}

    invalid = client.get(DISCOVER_PATH, params={"seed": "invalid;seed"})
    assert invalid.status_code == 422
    assert "X-Mock" not in invalid.headers
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
