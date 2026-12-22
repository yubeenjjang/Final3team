"""Guard the mock accessible route count without starting the API server."""

import unittest

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.mocks.store import get_public_mock_festival
from api.providers import subway_last_train
from api.schemas.routes import ReturnRouteRequest
from api.services import real_festival_info
from api.services.mock_routes import _mock_candidates


class MockAccessibleCandidateTests(unittest.TestCase):
    def test_partial_and_blocked_candidates_are_both_present(self):
        request = ReturnRouteRequest.model_validate({
            "request_id": "mock-acc-0001", "festival_id": "fst_000001",
            "destination": {"lat": 37.56, "lng": 126.99}, "route_preference": "accessible",
        })
        festival = get_public_mock_festival("fst_000001")
        self.assertIsNotNone(festival)
        candidates = _mock_candidates(request, festival, secondary=False, demo_bus=False)
        self.assertEqual(len(candidates), 2)
        self.assertEqual([candidate["accessible_status"] for candidate in candidates], ["partially_verified", "blocked"])


def test_selected_mock_route_has_fixed_subway_boarding_info(monkeypatch):
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    monkeypatch.setenv("TRANSIT_PROVIDER", "real")
    monkeypatch.setenv("SEOUL_SUBWAY_API_KEY", "synthetic-subway-key")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "synthetic-open-key")
    monkeypatch.setattr(real_festival_info, "get_service", lambda: pytest.fail("모의 후보가 실시간 조회를 시도했어요."))
    def unexpected(*args):
        pytest.fail("모의 후보가 막차 시간표 조회를 시도했어요.")
    monkeypatch.setattr(subway_last_train.SubwayLastTrain, "departures", unexpected)
    url = "/api/v1/routes/return"
    with TestClient(app) as client:
        ready = client.post(url, json={
            "request_id": "mock-acc-boarding", "festival_id": "fst_000001",
            "destination": {"lat": 37.56, "lng": 126.99}, "route_preference": "accessible",
        }, headers={"X-Mock-Scenario": "sync_ready"})
        assert ready.status_code == 200
        selected = client.get(
            f"{url}/{ready.json()['route_request_id']}", params={"candidate_id": "c1"},
            headers={"X-Route-Access-Token": ready.headers["X-Route-Access-Token"]},
        )
    assert selected.status_code == 200
    first, second = selected.json()["route_candidates"]
    assert first["mode_evidence"]["boarding_info"] == {
        "status": "available", "is_mock": True, "legs": [
            {"leg_index": index, "mode": "subway", "status": "available", "source": "mock",
             "arrivals": [{"arrival_order": 1, "is_last": False}], "last_service": {
                 "status": "available", "source": "mock", "day_type": "weekday",
                 "departures": [{"departs_at": "00:12", "next_day": True, "destination": "(모의) 종착역"}],
             }}
            for index in (1, 2)
        ],
    }
    assert "boarding_info" not in second["mode_evidence"]


if __name__ == "__main__":
    unittest.main()
