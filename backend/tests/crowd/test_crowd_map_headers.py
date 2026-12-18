from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from api.main import app
from api.services import crowd_map


def test_crowd_map_header_matches_real_only_body(monkeypatch):
    monkeypatch.setattr(
        crowd_map,
        "get_crowd_map",
        AsyncMock(return_value={"festival_id": "fst_000001", "is_mock": False,
                                "layers": {"population": {"status": "unavailable", "features": []}}}),
    )
    response = TestClient(app).get("/api/v1/festivals/fst_000001/crowd-map")
    assert response.status_code == 200
    assert response.json()["is_mock"] is False
    assert "X-Mock" not in response.headers


def test_crowd_map_validates_and_forwards_road_viewport(monkeypatch):
    service = AsyncMock(return_value={"layers": {"population": {"status": "unavailable"}}})
    monkeypatch.setattr(crowd_map, "get_crowd_map", service)
    client = TestClient(app)
    path = "/api/v1/festivals/fst_000001/crowd-map"
    assert client.get(path, params={"south": 37.55}).status_code == 422
    assert client.get(path, params={"south": 37.55, "west": 127, "north": 37.50, "east": 128}).status_code == 422
    assert client.get(path, params={"south": 37.55, "west": 126.9, "north": 37.58, "east": 127}).status_code == 200
    service.assert_awaited_once()
    assert service.await_args.kwargs["road_viewport"] == (37.55, 126.9, 37.58, 127)
