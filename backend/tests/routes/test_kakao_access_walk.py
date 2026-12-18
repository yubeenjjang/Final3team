"""Synthetic-only STEP 02-2 tests; MockTransport prevents external calls."""

import json
from copy import deepcopy
from types import SimpleNamespace

import httpx2
import pytest

from api.providers.kakao import KakaoClient, _candidate
from api.providers.kakao_walk import _cache, _walk_leg, _walk_leg_result, enrich_access_walks
from api.providers.quota import QuotaGuard
from api.services.seoul_areas import point_distance_m
from . import FIXTURES, QUERY, TEST_KEY


@pytest.fixture(autouse=True)
def settings(monkeypatch, tmp_path):
    monkeypatch.setenv("KAKAO_REST_API_KEY", TEST_KEY)
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(tmp_path / "quota.json"))
    monkeypatch.setenv("ROUTE_KAKAO_WALK_DAILY_LIMIT", "10")
    monkeypatch.setenv("KAKAO_ACCESS_WALK_ENABLED", "true")
    _cache.clear()
    yield
    _cache.clear()


def _body():
    return json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())


def _walk(request, *, bad_end=False, missing=False):
    p = request.url.params
    a = [float(p["start_y"]), float(p["start_x"])]
    b = [float(p["end_y"]), float(p["end_x"])]
    if bad_end:
        b[0] += 0.01
    distance = round(point_distance_m(*a, *b) * 1.1)
    return {"status": "OK", "route": {"properties": {"totalDistance": distance, "totalTime": 180},
                      "legs": [{"steps": [{"path": {"points": [] if missing else
                                  [[a[1], a[0]], [b[1], b[0]]]}}]}]}}


def test_access_walk_normalizes_and_keeps_transit_totals():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx2.Response(200, json=_body() if request.url.path.endswith("publictraffic") else _walk(request))

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        result = KakaoClient(http).query(QUERY)
    candidate = result.candidates[0]
    assert calls == ["/v2/routing/publictraffic", "/v2/routing/walk", "/v2/routing/walk"]
    assert [leg["mode"] for leg in candidate["legs"]] == ["walk", "bus", "walk"]
    assert candidate["walk_m_scope"] == "whole_route"
    assert candidate["walk_m"] == sum(leg["distance_m"] for leg in candidate["legs"] if leg["mode"] == "walk")
    assert candidate["access_walk_diagnostics"]["first"]["status"] == "added"
    assert candidate["access_walk_diagnostics"]["last"]["status"] == "added"
    assert candidate["duration_min"] == 18
    assert candidate["distance_m"] == 2636
    before = (candidate["walk_m"], candidate["duration_min"],
              [leg["duration_min"] for leg in candidate["legs"]])
    enrich_access_walks([candidate], QUERY.origin, QUERY.destination, lambda *_: pytest.fail("duplicate API call"), QuotaGuard())
    assert before == (candidate["walk_m"], candidate["duration_min"],
                      [leg["duration_min"] for leg in candidate["legs"]])


@pytest.mark.parametrize("failure", ["missing", "error", "timeout", "mismatch"])
def test_failed_or_invalid_walk_does_not_change_route(failure):
    count = 0

    def handler(request):
        nonlocal count
        if request.url.path.endswith("publictraffic"):
            return httpx2.Response(200, json=_body())
        count += 1
        if count == 1:
            if failure == "timeout":
                raise httpx2.ReadTimeout("synthetic timeout", request=request)
            return httpx2.Response(503 if failure == "error" else 200,
                                   json={} if failure == "error" else _walk(request, bad_end=failure == "mismatch",
                                                                            missing=failure == "missing"))
        return httpx2.Response(200, json=_walk(request))

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        candidate = KakaoClient(http).query(QUERY).candidates[0]
    assert [leg["mode"] for leg in candidate["legs"]] == ["bus", "walk"]
    assert candidate["walk_m_scope"] == "provided_segments_only"
    assert candidate["access_walk_diagnostics"]["first"]["reason"] == {
        "missing": "missing_step_geometry", "error": "api_temporary",
        "timeout": "api_timeout", "mismatch": "end_mismatch",
    }[failure]
    if failure == "mismatch":
        assert candidate["access_walk_diagnostics"]["first"]["connection_gap_m"] > 40
    else:
        assert "connection_gap_m" not in candidate["access_walk_diagnostics"]["first"]
    assert candidate["access_walk_diagnostics"]["last"]["status"] == "added"


def test_duplicate_pairs_use_one_walk_lookup_and_short_cache():
    body = _body()
    body["routes"] = [deepcopy(body["routes"][0]) for _ in range(3)]
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx2.Response(200, json=body if request.url.path.endswith("publictraffic") else _walk(request))

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        KakaoClient(http).query(QUERY)
        KakaoClient(http).query(QUERY)
    assert calls.count("/v2/routing/walk") == 2


def test_failed_pair_is_shared_across_candidates_without_retry():
    body = _body()
    body["routes"] = [deepcopy(body["routes"][0]) for _ in range(3)]
    walk_calls = 0

    def handler(request):
        nonlocal walk_calls
        if request.url.path.endswith("publictraffic"):
            return httpx2.Response(200, json=body)
        walk_calls += 1
        return httpx2.Response(200, json={"status": "START_LINK_NOT_FOUND"}
                               if walk_calls == 1 else _walk(request))

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        result = KakaoClient(http).query(QUERY)
    assert walk_calls == 2
    assert all(candidate["access_walk_diagnostics"]["first"]["reason"] == "api_start_link_not_found"
               for candidate in result.candidates)
    assert all(candidate["access_walk_diagnostics"]["last"]["status"] == "added"
               for candidate in result.candidates)


def test_start_mismatch_records_gap_without_counting_unobserved_walk():
    body = _body()
    body["routes"] = [deepcopy(body["routes"][0]) for _ in range(2)]
    calls = 0

    def handler(request):
        nonlocal calls
        if request.url.path.endswith("publictraffic"):
            return httpx2.Response(200, json=body)
        calls += 1
        response = _walk(request)
        if calls == 1:
            response["route"]["legs"][0]["steps"][0]["path"]["points"][0][1] += 0.001
        return httpx2.Response(200, json=response)

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        result = KakaoClient(http).query(QUERY)
    assert calls == 2  # One rejected first walk and one accepted last walk.
    for candidate in result.candidates:
        diag = candidate["access_walk_diagnostics"]["first"]
        assert diag["status"] == "unobserved"
        assert diag["reason"] == "start_mismatch"
        assert diag["connection_gap_m"] > 40
        assert [leg["mode"] for leg in candidate["legs"]] == ["bus", "walk"]
        assert candidate["walk_m_scope"] == "provided_segments_only"
        assert candidate["walk_m"] == candidate["legs"][-1]["distance_m"]


def test_default_off_and_daily_limit(monkeypatch):
    monkeypatch.delenv("KAKAO_ACCESS_WALK_ENABLED")
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx2.Response(200, json=_body() if request.url.path.endswith("publictraffic") else _walk(request))

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        assert KakaoClient(http).query(QUERY).candidates[0]["legs"][0]["mode"] == "bus"
        monkeypatch.setenv("KAKAO_ACCESS_WALK_ENABLED", "true")
        monkeypatch.setenv("ROUTE_KAKAO_WALK_DAILY_LIMIT", "1")
        candidate = KakaoClient(http).query(QUERY).candidates[0]
    assert calls.count("/v2/routing/walk") == 1
    assert candidate["walk_m_scope"] == "provided_segments_only"
    assert candidate["access_walk_diagnostics"]["last"]["reason"] == "quota_exceeded"


def test_subway_access_requires_station_name_line_and_location_match(monkeypatch):
    candidate = {"candidate_id": "c1", "walk_m": None, "legs": [{
        "mode": "subway", "line": "4호선", "stops": [{"name": "승차역"}, {"name": "하차역"}],
        "path": [[37.5, 127.0], [37.51, 127.01]],
    }]}
    origin, destination = (37.49, 126.99), (37.52, 127.02)
    calls = []

    def get(_path, params):
        calls.append(params)
        return _walk(SimpleNamespace(url=SimpleNamespace(params=params)))

    monkeypatch.setattr("api.providers.kakao_walk.match_station", lambda *_args, **_kwargs: {"status": "unknown"})
    enrich_access_walks([candidate], origin, destination, get, QuotaGuard())
    assert calls == []
    assert candidate["legs"][0]["mode"] == "subway"
    assert candidate["walk_m_scope"] == "provided_segments_only"
    assert candidate["access_walk_diagnostics"]["first"]["reason"] == "station_match_failed"

    def missing_master(*_args, **_kwargs):
        raise OSError("synthetic station master unavailable")

    monkeypatch.setattr("api.providers.kakao_walk.match_station", missing_master)
    enrich_access_walks([candidate], origin, destination, get, QuotaGuard())
    assert calls == []

    monkeypatch.setattr("api.providers.kakao_walk.match_station", lambda *_args, **_kwargs: {"status": "matched"})
    enrich_access_walks([candidate], origin, destination, get, QuotaGuard())
    assert len(calls) == 2
    assert [leg["mode"] for leg in candidate["legs"]] == ["walk", "subway", "walk"]
    assert candidate["walk_m_scope"] == "whole_route"


def test_walk_geometry_must_cover_reported_distance():
    start, end = (37.5, 127.0), (37.5001, 127.0001)
    body = {"status": "OK", "route": {
        "properties": {"totalDistance": 1000, "totalTime": 180},
        "legs": [{"steps": [{"path": {"points": [[start[1], start[0]], [end[1], end[0]]]}}]}],
    }}
    assert _walk_leg(body, start, end) is None
    assert _walk_leg_result(body, start, end)[1] == "distance_mismatch"


def test_walk_rejection_reasons_are_coordinate_free():
    start, end = (37.5, 127.0), (37.5001, 127.0001)
    distance = round(point_distance_m(*start, *end) * 1.1)
    valid = {"status": "OK", "route": {"properties": {"totalDistance": distance, "totalTime": 180},
             "legs": [{"steps": [{"path": {"points": [[start[1], start[0]], [end[1], end[0]]]}}]}]}}
    cases = [({"status": "START_LINK_NOT_FOUND"}, "api_start_link_not_found"),
             ({**valid, "route": {**valid["route"], "properties": {"totalDistance": None, "totalTime": 180}}},
              "invalid_distance_or_time")]
    bad_start = deepcopy(valid)
    bad_start["route"]["legs"][0]["steps"][0]["path"]["points"][0][1] += 0.01
    cases.append((bad_start, "start_mismatch"))
    bad_end = deepcopy(valid)
    bad_end["route"]["legs"][0]["steps"][0]["path"]["points"][-1][1] += 0.01
    cases.append((bad_end, "end_mismatch"))
    disconnected = deepcopy(valid)
    disconnected["route"]["legs"][0]["steps"].append({"path": {"points":
        [[end[1] + 0.01, end[0]], [end[1] + 0.011, end[0]]]}})
    cases.append((disconnected, "disconnected_steps"))
    for body, reason in cases:
        walk, found = _walk_leg_result(body, start, end)
        assert walk is None and found == reason
        assert "37." not in found and "127." not in found


def test_invalid_request_coordinates_do_not_call_api():
    candidate = {"candidate_id": "c1", "walk_m": None, "legs": [{
        "mode": "bus", "path": [[37.5, 127.0], [37.51, 127.01]],
    }]}
    enrich_access_walks([candidate], (float("nan"), 126.99), (float("nan"), 127.02),
                        lambda *_: pytest.fail("invalid coordinates must not call API"), QuotaGuard())
    assert candidate["access_walk_diagnostics"]["first"]["reason"] == "request_endpoint_invalid"
    assert candidate["access_walk_diagnostics"]["last"]["reason"] == "request_endpoint_invalid"


def test_malformed_walk_response_does_not_replace_missing_access():
    candidate = {"candidate_id": "c1", "walk_m": None, "legs": [{
        "mode": "bus", "path": [[37.5, 127.0], [37.51, 127.01]],
    }]}
    calls = 0

    def malformed(_path, _params):
        nonlocal calls
        calls += 1
        return [] if calls == 1 else {"status": "OK", "route": {"legs": "invalid"}}

    enrich_access_walks([candidate], (37.49, 126.99), (37.52, 127.02), malformed, QuotaGuard())
    assert calls == 2
    assert [leg["mode"] for leg in candidate["legs"]] == ["bus"]
    assert candidate["walk_m_scope"] == "provided_segments_only"


def test_walk_transport_failure_preserves_transit_route():
    candidate = {"candidate_id": "c1", "walk_m": None, "legs": [{
        "mode": "bus", "path": [[37.5, 127.0], [37.51, 127.01]],
    }]}

    def unavailable(_path, _params):
        raise OSError("synthetic connection failure")

    enrich_access_walks([candidate], (37.49, 126.99), (37.52, 127.02), unavailable, QuotaGuard())
    assert [leg["mode"] for leg in candidate["legs"]] == ["bus"]
    assert candidate["walk_m_scope"] == "provided_segments_only"


def test_unreported_transfer_walk_prevents_whole_route_scope_without_extra_lookup():
    route = deepcopy(_body()["routes"][0])
    bus = route["steps"][0]
    walk = deepcopy(bus)
    walk["properties"] = {"type": "WALKING", "time": 120, "distance": 80, "stops": []}
    route["properties"]["transfers"] = 1
    route["steps"] = [walk, bus, deepcopy(bus), deepcopy(walk)]
    candidate = _candidate(1, route)

    assert sum(1 for before, after in zip(candidate["legs"], candidate["legs"][1:])
               if before["mode"] == after["mode"] == "bus") == 1
    assert candidate["walk_m"] == 160
    assert [leg["distance_m"] for leg in (candidate["legs"][0], candidate["legs"][-1])] == [80, 80]
    assert candidate["walk_m_scope"] == "provided_segments_only"
    enrich_access_walks([candidate], QUERY.origin, QUERY.destination,
                        lambda *_: pytest.fail("no endpoint walk lookup needed"), QuotaGuard())
    assert candidate["walk_m"] == 160
    assert candidate["walk_m_scope"] == "provided_segments_only"


def test_unmeasured_supplied_walk_is_not_labeled_whole_route():
    route = deepcopy(_body()["routes"][0])
    bus = route["steps"][0]
    walk = deepcopy(bus)
    walk["properties"] = {"type": "WALKING", "time": 120, "distance": 80, "stops": []}
    unmeasured = deepcopy(walk)
    unmeasured["properties"].pop("distance")
    route["steps"] = [walk, bus, unmeasured]
    candidate = _candidate(1, route)

    assert candidate["walk_m"] is None
    assert candidate["walk_m_scope"] == "provided_segments_only"
    enrich_access_walks([candidate], QUERY.origin, QUERY.destination,
                        lambda *_: pytest.fail("no endpoint walk lookup needed"), QuotaGuard())
    assert candidate["walk_m"] is None
    assert candidate["walk_m_scope"] == "provided_segments_only"

def test_walk_enrichment_never_issues_more_than_two_lookups_per_journey():
    from api.providers.kakao_walk import MAX_WALK_LOOKUPS
    assert MAX_WALK_LOOKUPS == 2
    origin, destination = (37.49, 126.99), (37.52, 127.02)
    candidates = [{"legs": [{"mode": "bus", "duration_min": 5,
                               "path": [[37.5 + i * 0.001, 127.0], [37.501 + i * 0.001, 127.001]]}],
                   "walk_m": None} for i in range(3)]
    calls = []
    def get(path, params):
        calls.append(path)
        start = (params["start_y"], params["start_x"])
        end = (params["end_y"], params["end_x"])
        distance = round(point_distance_m(*start, *end) * 1.1)
        return {"status": "OK", "route": {"properties": {"totalDistance": distance,
                "totalTime": 180}, "legs": [{"steps": [{"path": {"points":
                [[start[1], start[0]], [end[1], end[0]]]}}]}]}}
    enrich_access_walks(candidates, origin, destination, get, QuotaGuard())
    assert len(calls) == 2
    assert candidates[1]["access_walk_diagnostics"]["first"]["reason"] == "request_budget_exceeded"
@pytest.mark.parametrize("festival_side,expected_side", [("first", "first"), ("last", "last")])
def test_festival_side_uses_two_call_budget_before_opposite_side(festival_side, expected_side):
    from api.providers.route_base import RouteQuery
    body = _body()
    body["routes"] = [deepcopy(body["routes"][0]) for _ in range(3)]
    calls = []
    def handler(request):
        calls.append((request.url.path, dict(request.url.params)))
        return httpx2.Response(200, json=body if request.url.path.endswith("publictraffic") else _walk(request))
    query = RouteQuery(QUERY.origin, QUERY.destination, festival_side=festival_side)
    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        result = KakaoClient(http).query(query)
    walks = [params for path, params in calls if path.endswith("/walk")]
    assert len(walks) <= 2
    assert len(walks) >= 1
    for params in walks:
        if expected_side == "first":
            assert float(params["start_y"]) == QUERY.origin[0]
        else:
            assert float(params["end_y"]) == QUERY.destination[0]
    assert all(expected_side in item["access_walk_diagnostics"] for item in result.candidates)
    assert all(("last" if expected_side == "first" else "first") not in item["access_walk_diagnostics"]
               or item["access_walk_diagnostics"]["last" if expected_side == "first" else "first"]["status"] == "provided"
               for item in result.candidates)