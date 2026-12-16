"""A90 응원봉 모드 수용 시험 (구현안 5절 B-3, B-6, B-8)."""
import time

from fastapi.testclient import TestClient

from api.services import onsite_glow

GLOW = "/api/v1/festivals/{}/glow"
ONGOING = "fst_000001"
UPCOMING = "fst_000002"


def test_glow_ongoing_festival(client: TestClient) -> None:
    before = time.time_ns() // 1_000_000
    response = client.get(GLOW.format(ONGOING))
    after = time.time_ns() // 1_000_000
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert body["onsite_available"] is True
    assert before <= body["server_now_ms"] <= after
    assert body["is_mock"] is False
    assert len(body["palette"]) >= 2


def test_B6_not_ongoing_festival_is_unavailable(client: TestClient) -> None:
    response = client.get(GLOW.format(UPCOMING))
    assert response.status_code == 200
    assert response.json()["onsite_available"] is False


def test_unknown_festival_404(client: TestClient) -> None:
    response = client.get(GLOW.format("fst_zzzzzz"))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "FESTIVAL_NOT_FOUND"


def test_B3_beat_is_slower_than_three_per_second(client: TestClient) -> None:
    assert onsite_glow.BEAT_MS >= onsite_glow.MIN_BEAT_MS
    assert client.get(GLOW.format(ONGOING)).json()["beat_ms"] >= 400


def test_B8_same_festival_same_palette(client: TestClient) -> None:
    first = client.get(GLOW.format(ONGOING)).json()["palette"]
    for _ in range(3):
        assert client.get(GLOW.format(ONGOING)).json()["palette"] == first
    assert onsite_glow.palette_for(ONGOING) == first
    for palette in onsite_glow.PALETTES:
        assert all(len(color) == 7 and color.startswith("#") for color in palette)


# ---------------------------------------------------------------- 시연용 축제 지정 (ONSITE_DEMO_FESTIVAL_IDS)
def test_demo_unset_keeps_upcoming_unavailable(client: TestClient, monkeypatch) -> None:
    monkeypatch.delenv("ONSITE_DEMO_FESTIVAL_IDS", raising=False)
    assert client.get(GLOW.format(UPCOMING)).json()["onsite_available"] is False


def test_demo_listed_festival_is_available_outside_prod(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ONSITE_DEMO_FESTIVAL_IDS", f" fst_999999 , {UPCOMING} ")
    assert client.get(GLOW.format(UPCOMING)).json()["onsite_available"] is True


def test_demo_ignored_in_prod(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("ONSITE_DEMO_FESTIVAL_IDS", UPCOMING)
    assert client.get(GLOW.format(UPCOMING)).json()["onsite_available"] is False
