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
