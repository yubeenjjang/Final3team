"""Guard the mock accessible route count without starting the API server."""

import unittest

from api.mocks.store import get_public_mock_festival
from api.schemas.routes import ReturnRouteRequest
from api.services.mock_routes import _mock_candidates


class MockAccessibleCandidateTests(unittest.TestCase):
    def test_verified_and_blocked_candidates_are_both_present(self):
        request = ReturnRouteRequest.model_validate({
            "request_id": "mock-acc-0001", "festival_id": "fst_000001",
            "destination": {"lat": 37.56, "lng": 126.99}, "route_preference": "accessible",
        })
        festival = get_public_mock_festival("fst_000001")
        self.assertIsNotNone(festival)
        candidates = _mock_candidates(request, festival, secondary=False, demo_bus=False)
        self.assertEqual(len(candidates), 2)
        self.assertEqual([candidate["accessible_status"] for candidate in candidates], ["verified", "blocked"])


if __name__ == "__main__":
    unittest.main()
