"""Offline official-shape and measured-denominator checks."""

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

from api.providers.kakao_walk import affiliate_walk_leg_result, enrich_access_walks
from api.providers.quota import QuotaGuard
from api.services.route_walk_population import evaluate_walk_population
from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog, point_distance_m


def test_affiliate_shape_reuses_existing_connection_validation():
    start, end = (37.5, 127.0), (37.5, 127.001)
    body = {"routes": [{"result_code": 0, "summary": {"distance": 90, "duration": 120},
                         "sections": [{"roads": [
                             {"vertexes": [127.0, 37.5, 127.0005, 37.5]},
                             {"vertexes": [127.0005, 37.5, 127.001, 37.5]},
                         ]}]}]}
    leg, reason = affiliate_walk_leg_result(body, start, end)
    assert reason is None and leg["mode"] == "walk" and leg["distance_m"] == 90
    assert leg["source"] == "kakao_affiliate_walk"
    assert affiliate_walk_leg_result(body, (37.5, 126.999), end)[1] == "start_mismatch"
    disconnected = deepcopy(body)
    disconnected["routes"][0]["sections"][0]["roads"][1]["vertexes"][0] += 0.001
    assert affiliate_walk_leg_result(disconnected, start, end)[1] == "disconnected_steps"
    assert affiliate_walk_leg_result({"routes": []}, start, end)[1] == "invalid_affiliate_response"


def test_restored_access_walk_can_lower_coverage_and_is_not_added_twice(monkeypatch, tmp_path):
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(tmp_path / "quota.json"))
    monkeypatch.setenv("ROUTE_KAKAO_WALK_DAILY_LIMIT", "10")
    origin, board = (37.5, 127.0), (37.5, 127.001)
    alight, destination = (37.5, 127.003), (37.5, 127.004)
    candidate = {"candidate_id": "c", "walk_m": None,
                 "legs": [{"mode": "bus", "duration_min": 10, "path": [list(board), list(alight)]}]}
    ring = [[37.499, 126.9995], [37.499, 127.0015], [37.501, 127.0015],
            [37.501, 126.9995], [37.499, 126.9995]]
    catalog = SeoulAreaCatalog((SeoulArea("A", "A", [[ring]]),), "synthetic")
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)

    async def get_area(_):
        return SimpleNamespace(status="ok", data=SimpleNamespace(congest_level="보통", observed_at=now))

    def evidence():
        return asyncio.run(evaluate_walk_population([candidate], get_area, provider="kakao",
                                                    catalog=catalog, now=now))[0]

    before = evidence()
    assert before["distance_coverage"] is None
    requests = []

    def get(_, params):
        requests.append((params["start_x"], params["end_x"]))
        start = [params["start_y"], params["start_x"]]
        end = [params["end_y"], params["end_x"]]
        distance = round(point_distance_m(*start, *end))
        return {"status": "OK", "route": {"properties": {"totalDistance": distance, "totalTime": 180},
                                          "legs": [{"steps": [{"path": {"points": [
                                              [start[1], start[0]], [end[1], end[0]]]}}]}]}}

    enrich_access_walks([candidate], origin, destination, get, QuotaGuard())
    after = evidence()
    assert len(requests) == 2
    assert candidate["walk_m"] == sum(leg["distance_m"] for leg in candidate["legs"] if leg["mode"] == "walk")
    assert after["provided_walk_distance_m"] > before["provided_walk_distance_m"]
    assert after["provided_walk_minutes"] == 6
    assert 0 < after["distance_coverage"] < 1 and 0 < after["time_coverage"] < 1
    assert after["whole_route_coverage_known"] is True
    enrich_access_walks([candidate], origin, destination, lambda *_: (_ for _ in ()).throw(AssertionError("duplicate")),
                        QuotaGuard())
    assert len(candidate["legs"]) == 3
