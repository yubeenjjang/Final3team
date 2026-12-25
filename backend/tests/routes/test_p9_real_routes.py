import asyncio
import hmac
import json
import logging
import re
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from threading import Barrier, Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Request, Response

from api.errors import ApiError
from api.main import app
from api.providers.kakao import KakaoClient
from api.providers.quota import QuotaProvider
from api.providers.route_base import (
    KST,
    ErrorKind,
    ProviderError,
    ProviderName,
    ProviderResult,
    RouteQuery,
    make_candidate,
)
from api.providers.tmap import TmapClient
from api.schemas.routes import ReturnRouteRequest, VisitRouteRequest
from api.services import real_routes, route_nearby_crowd, seoul_crowd
from . import FIXTURES, QUERY, TEST_KEY

_RETURN = "/api/v1/routes/return"
_VISIT = "/api/v1/routes/visit"
_TOKEN = "X-Route-Access-Token"
_BODY = {
    "request_id": "real-route-01", "festival_id": "fst_000001",
    "destination": {"lat": 37.5, "lng": 126.9},
}


@dataclass
class Clock:
    now: datetime = datetime(2026, 11, 23, 12, 4, tzinfo=KST)


@dataclass
class FakeProvider:
    name: ProviderName
    clock: Clock
    error: ErrorKind | None = None
    search_error: ErrorKind | None = None
    gate: Event | None = None
    entered: Event = field(default_factory=Event)
    queries: list[RouteQuery] = field(default_factory=list)
    searches: list[str] = field(default_factory=list)

    def query(self, query: RouteQuery) -> ProviderResult:
        self.queries.append(query)
        self.entered.set()
        if self.gate is not None and not self.gate.wait(8):
            raise ProviderError("timeout", self.name)
        if self.error is not None:
            raise ProviderError(self.error, self.name)
        result = make_candidate(
            1, duration_min=16, distance_m=1800, walk_m=400, transfers=0, fare_krw=1550,
            legs=[{"mode": "bus", "duration_min": 16, "path": [query.origin, query.destination]}],
            service_running=True,
            bus_crowding={"status": "unsupported", "reason": "혼잡 정보가 없어요."},
        )
        tier = "primary" if self.name == "tmap" else "secondary"
        return ProviderResult(self.name, tier, self.clock.now.isoformat(), [result], [])

    def search_place(self, query: str) -> tuple[float, float, str]:
        self.searches.append(query)
        if self.search_error is not None:
            raise ProviderError(self.search_error, self.name)
        return 37.5, 126.9, "검색 결과 이름"


@dataclass
class FakeQuota:
    unavailable: set[QuotaProvider] = field(default_factory=set)
    calls: list[QuotaProvider] = field(default_factory=list)

    def try_acquire(self, provider: QuotaProvider) -> bool:
        self.calls.append(provider)
        return provider not in self.unavailable


@dataclass
class Routes:
    client: TestClient
    service: real_routes.RealRouteService
    clock: Clock
    tmap: FakeProvider
    kakao: FakeProvider
    quota: FakeQuota

    def finish(self, route_id: str) -> None:
        async def wait_until_finished() -> None:
            task = self.service._records[route_id].task
            if task is not None:
                await asyncio.wait_for(asyncio.shield(task), timeout=2)

        assert self.client.portal is not None
        self.client.portal.call(wait_until_finished)


@pytest.fixture
def routes(monkeypatch: pytest.MonkeyPatch) -> Iterator[Routes]:
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_STORE", "memory")
    monkeypatch.setenv("ROUTE_KEY_SECRET", "TEST_KEY_DO_NOT_USE")
    monkeypatch.delenv("ROUTE_DEMO_SCENARIOS", raising=False)
    # Keep the in-memory fixture when local .env enables the real festival DB.
    monkeypatch.setenv("FESTIVAL_DATA", "mock")
    # Provider cache equality tests require stable observation inputs across independent requests.
    monkeypatch.setenv("CROWD_PROVIDER", "mock")
    monkeypatch.setenv("UTIC_ENABLED", "false")
    clock = Clock()
    tmap, kakao = FakeProvider("tmap", clock), FakeProvider("kakao", clock)
    quota = FakeQuota()
    service = real_routes.RealRouteService(
        tmap=lambda: tmap, kakao=lambda: kakao, quota=quota, now=lambda: clock.now,
    )
    monkeypatch.setattr(real_routes, "get_service", lambda: service)
    with TestClient(app) as client:
        try:
            yield Routes(client, service, clock, tmap, kakao, quota)
        finally:
            for provider in (tmap, kakao):
                if provider.gate is not None:
                    provider.gate.set()


def _body(response: Response, status: int) -> dict[str, Any]:
    assert response.status_code == status
    assert "X-Mock" not in response.headers
    assert response.headers["X-Request-ID"]
    body = response.json()
    if status < 400:
        assert body["is_mock"] is False
    else:
        assert body["error"]["request_id"] == response.headers["X-Request-ID"]
    return body


def _poll(routes: Routes, route: dict[str, Any], path: str = _RETURN) -> dict[str, Any]:
    url = f"{path}/{route['route_request_id']}"
    return _body(routes.client.get(url, headers={_TOKEN: route["route_access_token"]}), 200)


def _finished_return(routes: Routes, response: Response) -> tuple[dict[str, Any], str | None]:
    """Both sync completion and the documented 202 polling path are valid."""
    if response.status_code == 200:
        return _body(response, 200), response.headers.get(_TOKEN)
    pending = _body(response, 202)
    routes.finish(pending["route_request_id"])
    return _poll(routes, pending), pending["route_access_token"]


@pytest.mark.parametrize(("lookup_error", "recorded_status"), [
    (None, "success"),
    (ProviderError("no_result", "tmap"), "success"),
    (RuntimeError("synthetic upstream error"), "failed"),
])
def test_route_lookup_preserves_outcome_when_status_recording_fails(monkeypatch, caplog, lookup_error, recorded_status):
    clock = Clock()
    query = RouteQuery((37.5759, 126.9768), (37.5, 126.9), clock.now)
    result = FakeProvider("tmap", clock).query(query)
    lookup = Mock(return_value=result, side_effect=lookup_error)
    record = Mock(side_effect=TypeError("synthetic status details"))
    monkeypatch.setattr(real_routes, "record_sync_result", record)

    if lookup_error is None:
        assert real_routes.RealRouteService._observe_route_query("tmap", lookup, query) is result
    else:
        with pytest.raises(type(lookup_error)) as caught:
            real_routes.RealRouteService._observe_route_query("tmap", lookup, query)
        assert caught.value is lookup_error

    lookup.assert_called_once_with(query)
    record.assert_called_once_with("tmap", recorded_status)
    assert caplog.messages == ["경로 공급원 호출 상태 기록에 실패했습니다."]


def test_P9_primary_preserves_response_shape_and_ignores_mock_scenario(routes: Routes, monkeypatch) -> None:
    _synthetic_nearby_facilities(monkeypatch)
    citydata = _synthetic_citydata(monkeypatch, level_by_area={"SYN1": "여유"})
    ready = _body(routes.client.post(_RETURN, json=_BODY, headers={"X-Mock-Scenario": "overloaded"}), 200)
    assert set(ready) == {
        "route_request_id", "route_status", "direction", "festival_id", "origin",
        "destination", "travel_mode", "route_preference", "route_candidates", "provider", "provider_tier",
        "queried_at", "verification_status", "completed_valid_route", "constraint_status", "coverage",
        "route_recommendations",
        "score_version", "notices", "is_mock", "nearby_crowd_decision", "recommended_candidate_id",
    }
    assert ready["provider"] == "tmap"
    assert ready["provider_tier"] == "primary"
    assert ready["route_status"] == "ready"
    assert ready["completed_valid_route"] is True
    assert ready["score_version"] is None
    decision = ready["nearby_crowd_decision"]
    assert decision["status"] == "insufficient"
    assert decision["reason"] == "insufficient_connected_facilities"
    assert decision["evidence_kind"] == "unavailable"
    assert decision["recommended_candidate_id"] is ready["recommended_candidate_id"] is None
    assert decision["crowd_advantage"] is False
    assert "selection_basis" not in decision
    assert decision["diagnostics"]["observed_count"] == 0
    assert [(row["candidate_id"], row["level"], row["reason"]) for row in decision["evaluations"]] == [
        ("c1", None, "festival_walk_unverified"),
    ]
    assert ready["route_recommendations"]["less_crowded"]["status"] == "insufficient"
    assert set(ready["route_recommendations"]) == {
        "fastest", "min_walk", "fewest_transfers", "less_crowded", "accessible",
    }
    assert ready["destination"] == {"type": "place", "label": "37.5,126.9"}
    assert routes.tmap.queries == [RouteQuery((37.5759, 126.9768), (37.5, 126.9), routes.clock.now, "first")]
    assert routes.quota.calls == ["tmap"]
    citydata.assert_not_called()
    assert routes.client.get("/api/v1/health").headers["X-Mock"] == "true"


@pytest.mark.parametrize(("preference", "expected"), [
    ("fastest", ["c3", "c2", "c1"]),
    ("fewest_transfers", ["c1", "c3", "c2"]),
    ("min_walk", ["c2", "c1", "c3"]),
    ("less_crowded", ["c3", "c2", "c1"]),
    ("accessible", ["c1", "c3", "c2"]),
])
def test_real_candidate_order_matches_preference_across_cache_and_poll(routes, monkeypatch, preference, expected):
    monkeypatch.setenv("TMAP_APP_KEY", TEST_KEY)
    payload = json.loads((FIXTURES / "tmap_seoul.json").read_text())
    itineraries = payload["metaData"]["plan"]["itineraries"]
    sample = itineraries[0]
    itineraries[:] = [
        dict(sample, totalTime=duration * 60, transferCount=transfers, totalWalkDistance=walk)
        for duration, transfers, walk in [(19, 0, 600), (17, 2, 300), (17, 1, 800)]
    ]
    with Client(transport=MockTransport(lambda _: Response(200, json=payload))) as http:
        monkeypatch.setattr(routes.service, "_tmap", lambda: TmapClient(http))
        request = {**_BODY, "route_preference": preference}
        initial = routes.client.post(_RETURN, json=request)
        ready, token = _finished_return(routes, initial)
        cached, _ = _finished_return(routes, routes.client.post(
            _RETURN, json={**request, "request_id": "ranking-cache-01"}))
        polled = _body(routes.client.get(
            f"{_RETURN}/{ready['route_request_id']}", headers={_TOKEN: token},
        ), 200)

    candidates = ready["route_candidates"]
    assert [candidate["candidate_id"] for candidate in candidates] == expected
    assert {candidate["candidate_id"]: candidate["duration_min"] for candidate in candidates} == {
        "c1": 19, "c2": 17, "c3": 17,
    }
    assert polled["route_candidates"] == cached["route_candidates"] == candidates
    assert routes.quota.calls == ["tmap"]


@pytest.mark.parametrize(("scenario", "http_status", "final_status", "error"), [
    ("sync_ready", 200, "ready", None),
    ("async_unavailable", 202, "unavailable", "ROUTE_UPSTREAM_ERROR"),
    ("async_timeout", 202, "timed_out", "ROUTE_TIMEOUT"),
    ("overloaded", 503, None, "ROUTE_OVERLOADED"),
])
def test_demo_return_scenarios(routes, monkeypatch, scenario, http_status, final_status, error):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ROUTE_DEMO_SCENARIOS", "true")
    monkeypatch.setenv("ROUTE_STORE", "db")
    headers = {"X-Mock-Scenario": scenario}
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": f"demo-{scenario}"}, headers=headers)
    assert response.status_code == http_status and response.headers["X-Mock"] == "true"
    body = response.json()
    if final_status is None:
        assert body["error"]["code"] == error
    else:
        assert body["is_mock"] is True
        url = f"{_RETURN}/{body['route_request_id']}"
        headers[_TOKEN] = body["route_access_token"] if http_status == 202 else response.headers[_TOKEN]
        if http_status == 202:
            processing = routes.client.get(url, headers=headers)
            assert processing.headers["X-Mock"] == "true"
            assert processing.json()["route_status"] == "processing"
        else:
            url += "?candidate_id=c1"
        result = routes.client.get(url, headers=headers)
        assert result.status_code == 200 and result.headers["X-Mock"] == "true"
        assert result.json()["is_mock"] is True and result.json()["route_status"] == final_status
        if error:
            assert result.json()["error"]["code"] == error
        else:
            assert result.json()["route_candidates"][0]["candidate_id"] == "c1"
    assert not routes.quota.calls
    assert not routes.tmap.queries and not routes.kakao.queries and not routes.kakao.searches


def test_demo_visit_uses_header_for_submit_and_poll(routes, monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ROUTE_DEMO_SCENARIOS", "true")
    headers = {"X-Mock-Scenario": "async_ready"}
    response = routes.client.post(_VISIT, headers=headers, json={
        "request_id": "demo-visit-01", "festival_id": _BODY["festival_id"], "origin": _BODY["destination"],
    })
    assert response.status_code == 202 and response.headers["X-Mock"] == "true"
    body = response.json()
    assert body["is_mock"] is True
    headers[_TOKEN] = body["route_access_token"]
    url = body["status_url"]
    no_header = routes.client.get(url, headers={_TOKEN: headers[_TOKEN]})
    assert no_header.status_code == 404 and "X-Mock" not in no_header.headers
    for status in ("processing", "ready"):
        result = routes.client.get(url, headers=headers)
        assert result.status_code == 200 and result.headers["X-Mock"] == "true"
        assert result.json()["is_mock"] is True and result.json()["route_status"] == status
    assert not routes.quota.calls


@pytest.mark.parametrize(("app_env", "enabled", "send_header"), [
    ("local", "true", False), ("local", "false", True), ("prod", "true", True),
])
def test_demo_inactive_keeps_real_submit_and_poll(routes, monkeypatch, app_env, enabled, send_header):
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("ROUTE_DEMO_SCENARIOS", enabled)
    headers = {"X-Mock-Scenario": "overloaded"} if send_header else {}
    response = routes.client.post(_RETURN, json=_BODY, headers=headers)
    body = _body(response, 200)
    result = routes.client.get(
        f"{_RETURN}/{body['route_request_id']}", headers={**headers, _TOKEN: response.headers[_TOKEN]},
    )
    assert _body(result, 200)["route_status"] == "ready"
    assert routes.quota.calls == ["tmap"]


@pytest.mark.parametrize("mode", [None, "mock"])
def test_P9_mock_mode_does_not_select_real_service(
    routes: Routes, monkeypatch: pytest.MonkeyPatch, mode: str | None
) -> None:
    if mode is None:
        monkeypatch.delenv("ROUTE_PROVIDER")
    else:
        monkeypatch.setenv("ROUTE_PROVIDER", mode)
    response = routes.client.post(_RETURN, json=_BODY, headers={"X-Mock-Scenario": "sync_ready"})
    assert response.status_code == 200
    assert response.headers["X-Mock"] == "true"
    assert response.json()["is_mock"] is True
    assert not routes.quota.calls


def test_P9_visit_resolves_place_and_preserves_idempotency(routes: Routes) -> None:
    body = {
        "request_id": "real-visit-01", "festival_id": "fst_000001", "origin": {"query": "서울역"},
        "user_constraints": {"with_child": True, "wheelchair": True, "max_walk_m": 0},
    }
    ready = _body(routes.client.post(_VISIT, json=body), 200)
    assert ready["direction"] == "visit"
    assert ready["origin"] == {"type": "place", "label": "서울역"}
    assert ready["destination"]["type"] == "festival"
    assert ready["constraint_status"] == {
        "control": "unverified", "with_child": "not_verifiable",
        "wheelchair": "not_verifiable", "max_walk_m": "not_verifiable",
    }
    assert routes.tmap.queries[0].origin == (37.5, 126.9)
    assert routes.kakao.searches == ["서울역"]
    assert routes.quota.calls == ["kakao_local", "tmap"]
    assert _body(routes.client.post(_VISIT, json=dict(reversed(list(body.items())))), 200) == ready
    assert routes.kakao.searches == ["서울역"]
    assert "route_access_token" not in ready

    route_id = ready["route_request_id"]
    checks = (
        (routes.client.get(f"{_VISIT}/{route_id}"), 401, "UNAUTHORIZED"),
        (routes.client.get(f"{_VISIT}/{route_id}", headers={_TOKEN: "다른 토큰".encode()}), 403, "FORBIDDEN"),
        (routes.client.get(f"{_RETURN}/{route_id}", headers={_TOKEN: "다른 토큰".encode()}), 404,
         "ROUTE_REQUEST_NOT_FOUND"),
        (routes.client.get(f"{_VISIT}/rr_invalid-id"), 422, "VALIDATION_ERROR"),
        (routes.client.post(_VISIT, json={**body, "origin": {"query": "다른 장소"}}), 409,
         "IDEMPOTENCY_CONFLICT"),
    )
    for response, status, code in checks:
        assert _body(response, status)["error"]["code"] == code


def test_P10_festival_and_place_validation_precedes_provider_calls(routes: Routes) -> None:
    body = {**_BODY, "destination": {"query": "검색할 장소"}}
    routes.kakao.search_error = "no_result"
    missing = _body(routes.client.post(_RETURN, json={**body, "festival_id": "fst_999999"}), 404)
    no_coordinates = _body(routes.client.post(_RETURN, json={**body, "festival_id": "fst_000006"}), 400)
    unknown_place = _body(routes.client.post(_RETURN, json=body), 400)
    assert missing["error"]["code"] == "FESTIVAL_NOT_FOUND"
    assert no_coordinates["error"]["code"] == "FESTIVAL_LOCATION_UNKNOWN"
    assert unknown_place["error"]["code"] == "ROUTE_INVALID"
    assert routes.kakao.searches == ["검색할 장소"]
    assert routes.quota.calls == ["kakao_local"]
    assert not routes.tmap.queries and not routes.kakao.queries


@pytest.mark.parametrize("both", [False, True])
def test_P10_quota_skips_route_provider_calls(routes: Routes, both: bool) -> None:
    routes.quota.unavailable.add("tmap")
    if both:
        routes.quota.unavailable.add("kakao")
    body = _body(routes.client.post(_RETURN, json=_BODY), 200)
    assert not routes.tmap.queries
    assert routes.quota.calls == ["tmap", "kakao"]
    if both:
        assert not routes.kakao.queries
        assert body["error"]["code"] == "ROUTE_QUOTA_EXCEEDED"
        assert body["error"]["retryable"] is False
    else:
        assert body["provider"] == "kakao"
        assert len(routes.kakao.queries) == 1


@pytest.mark.parametrize("kind", ["too_close", "bad_request"])
def test_P10_invalid_primary_route_does_not_fall_back(routes: Routes, kind: ErrorKind) -> None:
    routes.tmap.error = kind
    failure = _body(routes.client.post(_RETURN, json=_BODY), 200)
    assert failure["route_status"] == "unavailable"
    assert failure["completed_valid_route"] is False
    code = "ROUTE_NO_RESULT" if kind == "too_close" else "ROUTE_INVALID"
    assert failure["error"]["code"] == code
    assert failure["error"]["retryable"] is False
    if kind == "too_close":
        assert failure["error"]["message"] == "걸어서 갈 수 있는 거리예요"
    assert not routes.kakao.queries
    assert routes.quota.calls == ["tmap"]


def test_P10_cache_key_uses_hmac_and_rounded_coordinates(routes: Routes) -> None:
    original = _body(routes.client.post(_RETURN, json=_BODY), 200)
    second = _body(routes.client.post(_RETURN, json={
        **_BODY, "request_id": "real-route-02", "destination": {"lat": 37.50001, "lng": 126.90001},
    }), 200)
    assert original["route_request_id"] != second["route_request_id"]
    assert second["destination"]["label"] == "37.50001,126.90001"
    assert original["route_candidates"] == second["route_candidates"]
    assert len(routes.tmap.queries) == 1
    key, = routes.service._cache
    assert re.fullmatch(r"v2:[0-9a-f]{64}", key)
    assert all(coordinate not in key for coordinate in ("37.5759", "126.9768", "37.5000", "126.9000"))


@pytest.mark.parametrize("conditions", [
    {"user_constraints": {"with_child": True}},
    {"user_constraints": {"wheelchair": True}},
    {"user_constraints": {"max_walk_m": 0}},
    {"travel_mode": "walk"},
])
def test_P23_cache_and_idempotency_distinguish_request_conditions(routes: Routes, conditions) -> None:
    first = _body(routes.client.post(_RETURN, json=_BODY), 200)
    same = _body(routes.client.post(_RETURN, json={
        **_BODY, "request_id": "same-conditions", "departure": "now",
        "user_constraints": {"max_walk_m": None, "wheelchair": False, "with_child": False},
    }), 200)
    assert len(routes.tmap.queries) == 1
    assert routes.service._records[first["route_request_id"]].route_key == (
        routes.service._records[same["route_request_id"]].route_key
    )

    different = _body(routes.client.post(_RETURN, json={
        **_BODY, **conditions, "request_id": "different-conditions",
    }), 200)
    assert routes.service._records[different["route_request_id"]].route_key != (
        routes.service._records[first["route_request_id"]].route_key
    )
    assert len(routes.tmap.queries) == 2
    conflict = _body(routes.client.post(_RETURN, json={**_BODY, **conditions}), 409)
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_preferences_share_one_tmap_result_but_rank_candidates_independently(routes: Routes) -> None:
    fastest = _body(routes.client.post(_RETURN, json=_BODY), 200)
    walking = _body(routes.client.post(_RETURN, json={
        **_BODY, "request_id": "shared-min-walk", "route_preference": "min_walk",
    }), 200)
    assert len(routes.tmap.queries) == 1
    assert routes.service._records[fastest["route_request_id"]].route_key == (
        routes.service._records[walking["route_request_id"]].route_key
    )
    assert walking["route_preference"] == "min_walk"
    assert set(walking["route_recommendations"]) == {
        "fastest", "min_walk", "fewest_transfers", "less_crowded", "accessible",
    }


def test_P23_route_key_includes_direction_departure_control_and_provider(routes: Routes) -> None:
    async def keys():
        request = ReturnRouteRequest(**_BODY)
        query = RouteQuery((37.5759, 126.9768), (37.5, 126.9), routes.clock.now, "first")
        service = routes.service
        record = service._new_record("return", request, "", "", "", "")
        key = service._route_key(record, query, "tmap")
        assert key == service._route_key(record, query, "tmap")
        assert key != service._route_key(record, query, "kakao")

        record.control = real_routes.ControlSnapshot("cv2")
        assert key != service._route_key(record, query, "tmap")
        record.control = real_routes.ControlSnapshot()
        record.direction = "visit"
        record.request = VisitRouteRequest(**request.model_dump())
        assert key != service._route_key(record, query, "tmap")
        record.direction = "return"
        record.request = request
        record.depart_at += timedelta(minutes=5)
        assert key != service._route_key(record, query, "tmap")

        encoded = {
            "direction": "return", "festival_id": "fst_000001",
            "origin_type": "festival", "destination_type": "place",
            "origin": ["37.5759", "126.9768"], "destination": ["37.5000", "126.9000"],
            "travel_mode": "transit",
            "user_constraints": {"with_child": False, "wheelchair": False, "max_walk_m": None},
            "departure": "now", "departure_bucket": int(routes.clock.now.timestamp()) // 300,
            "control_version": "none", "provider": "tmap",
        }
        normalized = json.dumps(encoded, sort_keys=True, separators=(",", ":"))
        expected = hmac.digest(TEST_KEY.encode(), f"route-key-v2:{normalized}".encode(), "sha256").hex()
        assert key == f"v2:{expected}"

    asyncio.run(keys())


def test_P10_five_concurrent_requests_share_one_tmap_call(routes: Routes) -> None:
    routes.tmap.gate = Event()
    start = Barrier(5)

    def submit(index: int) -> Response:
        start.wait(timeout=2)
        return routes.client.post(_RETURN, json={**_BODY, "request_id": f"real-parallel-{index}"})

    async def wait_for_five_requests() -> None:
        async with asyncio.timeout(2):
            while len(routes.service._records) != 5:
                await asyncio.sleep(0.01)

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(submit, index) for index in range(5)]
        try:
            assert routes.client.portal is not None
            routes.client.portal.call(wait_for_five_requests)
            assert routes.tmap.entered.wait(2)
        finally:
            routes.tmap.gate.set()
        ready = [_body(future.result(timeout=3), 200) for future in futures]
    assert len({response["route_request_id"] for response in ready}) == 5
    assert all(response["route_status"] == "ready" for response in ready)
    assert len(routes.tmap.queries) == 1
    assert routes.quota.calls == ["tmap"]


def test_P23_kakao_fallback_uses_its_own_provider_key(routes: Routes) -> None:
    routes.clock.now -= timedelta(minutes=1)
    tmap = _body(routes.client.post(_RETURN, json=_BODY), 200)
    routes.clock.now += timedelta(seconds=61)
    routes.tmap.error = "temporary"
    kakao = _body(routes.client.post(_RETURN, json={**_BODY, "request_id": "kakao-fallback"}), 200)

    assert (tmap["provider"], kakao["provider"]) == ("tmap", "kakao")
    assert routes.service._records[tmap["route_request_id"]].route_key != (
        routes.service._records[kakao["route_request_id"]].route_key
    )
    assert not routes.service._cache


def test_P11_secondary_response_is_only_available_on_sync_post(routes: Routes) -> None:
    routes.tmap.error = "temporary"
    ready = _body(routes.client.post(_RETURN, json=_BODY), 200)
    assert ready["provider"] == "kakao"
    assert ready["provider_tier"] == "secondary"
    assert ready["completed_valid_route"] is True
    assert "route_access_token" not in ready
    failed = _body(routes.client.post(_RETURN, json=_BODY), 200)
    assert failed["route_status"] == "unavailable"
    assert failed["completed_valid_route"] is False
    assert failed["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert failed["error"]["retryable"] is True
    assert "route_candidates" not in failed
    assert "route_access_token" not in failed
    assert not routes.service._cache and not routes.service._flights
    record = routes.service._records[ready["route_request_id"]]
    assert record.cached is None and record.task is None
    assert len(routes.kakao.queries) == 1


def test_failed_request_rejects_changed_body_and_new_id_requeries(routes: Routes) -> None:
    routes.tmap.error = routes.kakao.error = "temporary"
    failed = _body(routes.client.post(_RETURN, json=_BODY), 200)
    assert failed["route_status"] == "unavailable"
    assert failed["error"]["code"] == "ROUTE_UPSTREAM_ERROR"
    assert len(routes.tmap.queries) == len(routes.kakao.queries) == 1

    changed = {**_BODY, "travel_mode": "walk"}
    conflict = _body(routes.client.post(_RETURN, json=changed), 409)
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(routes.tmap.queries) == len(routes.kakao.queries) == 1

    fresh = _body(routes.client.post(_RETURN, json={**_BODY, "request_id": "new-route-request"}), 200)
    assert fresh["route_request_id"] != failed["route_request_id"]
    assert len(routes.tmap.queries) == len(routes.kakao.queries) == 2


def _synthetic_nearby_facilities(monkeypatch, *, area_count=2):
    # Synthetic geography isolates discovery/mapping while keeping collection and selection real.
    facilities = [
        {"facility_id": f"c{i}", "lat": 37.5, "lng": 126.9 + i / 1000}
        for i in range(1, area_count + 1)
    ]
    monkeypatch.setattr(route_nearby_crowd, "nearby_facilities",
                        lambda *_: {"subway": facilities, "bus": []})
    monkeypatch.setattr(route_nearby_crowd, "_map_facilities", lambda points: [
        ((SimpleNamespace(code=f"SYN{i}", name=f"Synthetic area {i}"),), 0, None)
        for i, _ in enumerate(points, 1)
    ])
    monkeypatch.setattr(route_nearby_crowd, "identify_facility", lambda candidate, *_: {
        "status": "identified", "mode": "subway", "facility_id": candidate["candidate_id"],
    })
    monkeypatch.setattr(route_nearby_crowd, "festival_walk_failure", lambda *_: None)


def _synthetic_citydata(monkeypatch, *, level_by_area):
    async def get_area(area):
        level = level_by_area.get(area.code)
        if level is None:
            return None
        return SimpleNamespace(area_code=area.code, status="ok", data=SimpleNamespace(
            observed_at=datetime.now(KST), congest_level=level, population_min=100, population_max=200,
        ))

    fetch = AsyncMock(side_effect=get_area)
    monkeypatch.setattr(seoul_crowd, "get_service", lambda: SimpleNamespace(get_area=fetch))
    return fetch


def _interrupt_nearby_collection(monkeypatch):
    from api.services import route_station_population

    # Cancel at the request deadline after the engine has assembled a temporary evaluation.
    async def collect(candidates, *args, diagnostics, **kwargs):
        diagnostics.update(stage="connection", evaluations=[{
            "candidate_id": candidates[0]["candidate_id"], "reason": "unobserved_facility",
            "unmapped_candidate": candidates[0],
        }])
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    cancelled = Event()
    monkeypatch.setattr(route_station_population, "DEFAULT_COLLECTION_TIMEOUT_S", 0.12)
    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", AsyncMock(side_effect=collect))
    return cancelled


def _assert_no_kakao_crowd_followup(routes, body, token):
    route_id = body["route_request_id"]
    record = routes.service._records[route_id]
    assert record.task is None and record.cached is None and record.request is None
    assert record.crowd_v2 is None and record.nearby_crowd_decision is None
    entry = routes.service._secondary_selections[route_id]
    assert entry.crowd_summary is None
    assert '"path"' not in json.dumps(entry.candidates)
    assert route_id not in routes.service._crowd_tasks
    url = f"{_RETURN}/{route_id}?crowd_only=true"
    assert routes.client.get(url).status_code == 401
    assert routes.client.get(url, headers={_TOKEN: "wrong"}).status_code == 403
    followup = routes.client.get(url, headers={_TOKEN: token})
    assert followup.status_code == 200
    assert followup.json() == {
        "route_request_id": route_id, "route_status": "ready", "crowd_status": "expired",
    }


def test_P11_kakao_crowd_timeout_keeps_route_without_persisted_followup(
    routes, monkeypatch,
):
    cancelled = _interrupt_nearby_collection(monkeypatch)
    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    persist = Mock(wraps=routes.service._persist_result)
    register = AsyncMock(wraps=routes.service._register_crowd_redis)
    store = AsyncMock(wraps=routes.service._store_crowd_redis)
    monkeypatch.setattr(routes.service, "_persist_result", persist)
    monkeypatch.setattr(routes.service, "_register_crowd_redis", register)
    monkeypatch.setattr(routes.service, "_store_crowd_redis", store)
    original_query = routes.kakao.query

    def query_with_provider_raw(query):
        result = original_query(query)
        result.candidates[0]["raw_provider"] = "synthetic kakao raw payload"
        return result

    monkeypatch.setattr(routes.kakao, "query", query_with_provider_raw)
    started = time.monotonic()
    response = routes.client.post(_RETURN, json={
        **_BODY, "request_id": "crowd-followup", "destination": {"query": "synthetic private destination"},
    })
    assert time.monotonic() - started < 3.0
    body = _body(response, 200)
    assert cancelled.is_set()
    assert body["provider"] == "kakao" and body["route_status"] == "ready"
    assert body["route_candidates"][0]["legs"][0]["path"]
    decision = body["nearby_crowd_decision"]
    assert decision["status"] == "insufficient" and decision["reason"] == "nearby_timeout"
    assert decision["evaluations"] == [{"candidate_id": "c1", "reason": "unobserved_facility"}]
    assert body["recommended_candidate_id"] is None
    _assert_no_kakao_crowd_followup(routes, body, response.headers[_TOKEN])
    entry = routes.service._secondary_selections[body["route_request_id"]]
    for saved in (decision, entry.candidates):
        serialized = json.dumps(saved)
        assert "synthetic kakao raw payload" not in serialized
        assert "synthetic private destination" not in serialized
    for write in (persist, register, store):
        write.assert_not_called()
    assert len(routes.kakao.queries) == 1


def test_P11_kakao_inline_crowd_finishes_in_a04_without_redis(routes, monkeypatch):
    from shared import redis

    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    _synthetic_nearby_facilities(monkeypatch)
    citydata = _synthetic_citydata(monkeypatch, level_by_area={"SYN1": "여유"})
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    monkeypatch.setattr(redis, "get_redis", lambda: None)
    register = AsyncMock(wraps=routes.service._register_crowd_redis)
    store = AsyncMock(wraps=routes.service._store_crowd_redis)
    monkeypatch.setattr(routes.service, "_register_crowd_redis", register)
    monkeypatch.setattr(routes.service, "_store_crowd_redis", store)
    started = time.monotonic()
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "kakao-inline-fast"})
    assert time.monotonic() - started < 3.0
    body = _body(response, 200)
    assert body["provider"] == "kakao" and body["route_status"] == "ready"
    decision = body["nearby_crowd_decision"]
    assert decision["status"] == "recommended" and decision["reason"] == "solo_quiet_official"
    assert decision["recommended_candidate_id"] == body["recommended_candidate_id"] == "c1"
    assert citydata.await_count == 2
    _assert_no_kakao_crowd_followup(routes, body, response.headers[_TOKEN])
    register.assert_not_called()
    store.assert_not_called()
    assert len(routes.kakao.queries) == 1


def test_P11_kakao_inline_existing_engine_with_mock_population(routes, monkeypatch):
    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    _synthetic_nearby_facilities(monkeypatch)
    citydata = _synthetic_citydata(monkeypatch, level_by_area={"SYN1": "여유"})
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "kakao-inline-engine"})
    body = _body(response, 200)
    assert body["provider"] == "kakao" and body["route_status"] == "ready"
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1"]
    decision = body["nearby_crowd_decision"]
    assert decision["status"] == "insufficient" and decision["diagnostics"]["mapped_count"] == 2
    assert decision["diagnostics"]["observed_count"] == 0
    assert decision["recommended_candidate_id"] is body["recommended_candidate_id"] is None
    assert body["route_recommendations"]["less_crowded"]["status"] == "insufficient"
    citydata.assert_not_called()
    assert len(routes.kakao.queries) == 1


def test_P11_failed_public_preload_keeps_general_route_without_crowd_file_io(
    routes: Routes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from api.services import metro_map, route_step46_open_data

    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", False)
    original_query = routes.kakao.query

    def walking_candidate(query):
        # Isolate crowd I/O from the separate bus-boarding selection lookup.
        result = original_query(query)
        result.candidates[0]["legs"][0]["mode"] = "walk"
        return result

    monkeypatch.setattr(routes.kakao, "query", walking_candidate)
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    metro_catalog = Mock(wraps=metro_map.load_catalog)
    bis_catalog = Mock(wraps=real_routes._bus_catalog_if_available)
    historical = Mock(wraps=route_step46_open_data.load_line9_2026)
    monkeypatch.setattr(metro_map, "load_catalog", metro_catalog)
    monkeypatch.setattr(real_routes, "_bus_catalog_if_available", bis_catalog)
    monkeypatch.setattr(route_step46_open_data, "load_line9_2026", historical)
    citydata = _synthetic_citydata(monkeypatch, level_by_area={})
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "kakao-preload-failed"})
    body = _body(response, 200)
    assert body["provider"] == "kakao" and body["route_status"] == "ready"
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1"]
    decision = body["nearby_crowd_decision"]
    assert decision["status"] == "insufficient" and decision["reason"] == "insufficient_sync_time"
    assert decision["diagnostics"]["stage"] == "live_area_preload"
    assert decision["evaluations"] == []
    for dependency in (metro_catalog, bis_catalog, historical, citydata):
        dependency.assert_not_called()
    assert len(routes.kakao.queries) == 1


def test_kakao_selection_expires_without_lookup(routes, monkeypatch):
    monkeypatch.setattr(real_routes, "_CACHE_TTL_S", 0.03)
    routes.tmap.error = "temporary"
    ready = routes.client.post(_RETURN, json=_BODY)
    assert ready.status_code == 200 and ready.json()["provider"] == "kakao"
    route_id = ready.json()["route_request_id"]
    token = ready.headers[_TOKEN]

    async def wait_for_expiration():
        async with asyncio.timeout(1):
            while route_id in routes.service._secondary_selections:
                await asyncio.sleep(0.005)

    routes.client.portal.call(wait_for_expiration)
    assert route_id not in routes.service._secondary_selections
    for headers, status, code in (
        ({_TOKEN: token}, 410, "ROUTE_RESULT_EXPIRED"),
        ({}, 401, "UNAUTHORIZED"),
        ({_TOKEN: "rrt_WRONGTOKENSYNTHETICTEST1"}, 403, "FORBIDDEN"),
    ):
        response = routes.client.get(f"{_RETURN}/{route_id}", headers=headers, params={"candidate_id": "c1"})
        assert response.status_code == status
        assert response.json()["error"]["code"] == code
    assert len(routes.kakao.queries) == 1


def test_kakao_selection_expiry_in_db_mode_keeps_only_request_id(routes, monkeypatch):
    async def check():
        store = Mock()
        service = real_routes.RealRouteService(store=store, now=lambda: routes.clock.now)
        route_id = "rr_SYNTHETIC_DB"
        token = service.return_selection_token(route_id)
        record = service._new_record(
            "return", ReturnRouteRequest.model_validate(_BODY), "test-key", "test-body", route_id, token,
        )
        result = routes.kakao.query(RouteQuery((37.5, 126.9), (37.6, 127.0), routes.clock.now))
        monkeypatch.setattr(real_routes, "_CACHE_TTL_S", 0.02)
        service._remember_secondary(record, result)
        await service._secondary_selections[route_id].expiry_task
        assert service._expired_db_secondary_ids == {route_id}
        assert not service._secondary_selections and not service._records
        assert store.mock_calls == []
        for supplied, expected in ((token, 410), (None, 401), ("wrong", 403)):
            with pytest.raises(ApiError) as exc:
                await service.secondary_selection(route_id, supplied, "c1")
            assert exc.value.status == expected
        assert store.mock_calls == []

    routes.client.portal.call(check)


def test_kakao_selection_expiry_leaves_replacement(routes, monkeypatch):
    async def check():
        service = routes.service
        record = service._new_record(
            "return", ReturnRouteRequest.model_validate(_BODY), "test-key", "test-body", "rr_SYNTHETIC", "test-token",
        )
        result = routes.kakao.query(RouteQuery((37.5, 126.9), (37.6, 127.0), routes.clock.now))
        monkeypatch.setattr(real_routes, "_CACHE_TTL_S", 0.02)
        service._remember_secondary(record, result)
        original = service._secondary_selections[record.route_id]
        await asyncio.sleep(0)
        first_timer = original.expiry_task
        assert first_timer is not None
        monkeypatch.setattr(real_routes, "_CACHE_TTL_S", 60)
        service._remember_secondary(record, result)
        replacement = service._secondary_selections[record.route_id]
        await asyncio.gather(first_timer, return_exceptions=True)
        assert original is not replacement
        assert service._secondary_selections[record.route_id] is replacement
        assert await service.secondary_selection(record.route_id, record.access_token, "c1") is not None

    routes.client.portal.call(check)


@pytest.mark.parametrize("shutdown", [False, True])
def test_kakao_selection_cancels_pending_identification(routes, monkeypatch, tmp_path, shutdown):
    from api.services import access_connection_points, bus_route_identity

    release = Event()
    bus_started, subway_started = Event(), Event()
    bus_inputs, retained_legs = [], []
    service = routes.service
    resolve_bus = service._resolve_secondary_bus

    async def capture_bus_inputs(entry, inputs):
        bus_inputs.append(inputs)
        await resolve_bus(entry, inputs)

    def identify_bus(leg, _catalog):
        retained_legs.append(leg)
        bus_started.set()
        release.wait()
        return {"status": "unobserved"}

    def identify_subway(*_):
        subway_started.set()
        release.wait()
        return {"status": "unconfirmed"}

    monkeypatch.setattr(service, "_resolve_secondary_bus", capture_bus_inputs)
    monkeypatch.setenv("ROUTE_ROAD_SOURCE_DIR", str(tmp_path))
    monkeypatch.setattr(real_routes, "_bus_catalog_if_available", lambda *_: object())
    monkeypatch.setattr(bus_route_identity, "identify_bus_leg", identify_bus)
    monkeypatch.setattr(access_connection_points, "subway_entrance_points", identify_subway)

    async def check():
        record = service._new_record(
            "return", ReturnRouteRequest.model_validate(_BODY), "test-key", "test-body", "rr_SYNTHETIC", "test-token",
        )
        result = routes.kakao.query(RouteQuery((37.5, 126.9), (37.6, 127.0), routes.clock.now))
        result.candidates[0]["legs"].append({"mode": "subway", "line": "1호선",
                                             "stops": [{"name": "가역"}, {"name": "나역"}]})
        monkeypatch.setattr(real_routes, "_CACHE_TTL_S", 60 if shutdown else 1.5)
        service._remember_secondary(record, result)
        entry = service._secondary_selections[record.route_id]
        tasks = (entry.identification_task, entry.station_task)
        async with asyncio.timeout(1):
            while not (bus_started.is_set() and subway_started.is_set()):
                await asyncio.sleep(0.005)
        assert retained_legs[0]["path"]
        expiry_task = entry.expiry_task
        assert expiry_task is not None
        if shutdown:
            expiry_task.cancel()
        await asyncio.gather(expiry_task, return_exceptions=shutdown)
        await asyncio.wait(tasks, timeout=0.5)
        assert all(task.cancelled() for task in tasks)
        assert entry.identification_task is entry.station_task is entry.expiry_task is None
        assert bus_inputs == [{}] and retained_legs == [{}]
        assert record.route_id not in service._secondary_selections

    try:
        routes.client.portal.call(check)
    finally:
        release.set()


def test_P11_internal_kakao_returns_same_request_decision(routes: Routes, monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services import assistant_internal, assistant_destination

    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    monkeypatch.setattr(assistant_internal, "verify_route_caller", lambda *_: SimpleNamespace(run_id="run_test_inline"))
    monkeypatch.setattr(assistant_destination, "delete_destination", lambda *_: None)
    response = routes.client.post(_RETURN, json={**_BODY, "request_id": "internal-kakao-inline"})
    assert response.status_code == 200
    body = response.json()
    assert body["route_status"] == "ready" and body["completed_valid_route"] is True
    assert body["provider"] == "kakao" and body["provider_tier"] == "secondary"
    assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1"]
    assert body["score_version"] is body["recommended_candidate_id"] is None
    assert {"nearby_crowd_decision", "crowd_decision", "route_access_token"}.isdisjoint(body)
    assert _TOKEN not in response.headers
    assert response.headers["Cache-Control"] == "private, no-store"
    assert routes.quota.calls == ["tmap", "kakao"]
    assert len(routes.kakao.queries) == 1


@pytest.mark.parametrize("expect_sync", [True, False], ids=["sync-200", "accepted-202"])
def test_P11_authenticated_internal_kakao_to_supervisor_scope(
    routes: Routes, monkeypatch: pytest.MonkeyPatch, expect_sync: bool,
) -> None:
    from api.jobs.assistant_runner import _route_metadata
    from api.services import assistant_internal
    from agents.roles.route import RouteAgent
    from agents.roles.supervisor import SupervisorAgent, SupervisorRequest
    from agents.conversation_memory import ConversationMemory
    from backend.tests.api.test_assistant_internal_route import _start_memory_run, _internal_headers

    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, "offline-internal-token")
    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    run, _ = _start_memory_run(routes.client, f"offline-internal-kakao-{expect_sync}")
    body = {**_BODY, "request_id": "internal-kakao-real-auth"}
    headers = _internal_headers(run["run_id"], run["conversation_id"], "offline-internal-token")
    gate = asyncio.Event()
    looked_up = Event()
    if not expect_sync:
        # Hold completion after the Kakao lookup, so this request crosses its sync window.
        nearby = real_routes._nearby_decision

        async def hold_after_lookup(record, source, *args):
            assert source.provider == "kakao"
            looked_up.set()
            await gate.wait()
            return await nearby(record, source, *args)

        monkeypatch.setattr(real_routes, "_nearby_decision", hold_after_lookup)
        monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.2)
        monkeypatch.setattr(real_routes, "_KAKAO_SYNC_WAIT_S", 0.35)
    try:
        response = routes.client.post(_RETURN, json=body, headers=headers)
    finally:
        routes.client.portal.call(gate.set)
    expected_status = 200 if expect_sync else 202
    assert response.status_code == expected_status
    payload = response.json()
    route_id = payload["route_request_id"]
    assert _TOKEN not in response.headers and "route_access_token" not in payload
    assert response.headers["Cache-Control"] == "private, no-store"
    assert routes.client.post(_RETURN, json=body, headers={**headers,
        assistant_internal.INTERNAL_TOKEN_HEADER: "wrong"}).status_code == 403

    scoped = _route_metadata(expected_status, payload, allow_sync_completion=True)
    if expect_sync:
        assert scoped == {"route_request_id": route_id, "route_status": "ready", "provider": "kakao",
                          "is_mock": False, "completed_valid_route": True, "queried_at": payload["queried_at"],
                          "completion_kind": "kakao_sync_valid"}
        assert payload["route_candidates"][0]["legs"][0]["path"]
    else:
        assert looked_up.is_set()
        assert payload == {"route_request_id": route_id, "route_status": "queued", "is_mock": False,
                           "status_url": f"{_RETURN}/{route_id}", "retry_after_s": 2}
        assert scoped == {"route_request_id": route_id, "route_status": "queued", "is_mock": False}
        routes.finish(route_id)
        polled = _body(routes.client.get(payload["status_url"], headers=headers), 200)
        assert polled["route_status"] == "unavailable"
        assert polled["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
        assert {"route_access_token", "route_candidates"}.isdisjoint(polled)

    # Even if an upstream payload includes a token or a candidate, metadata is the boundary.
    assert _route_metadata(expected_status, {**payload, "route_access_token": "synthetic-unused-token",
        "route_candidates": [{"summary": "synthetic-hidden-candidate", "legs": [{"path": [[1, 2]]}]}]},
        allow_sync_completion=True) == scoped
    agent = RouteAgent(lambda *_: {"ok": True, "data": scoped})
    result = SupervisorAgent(None, agent).run(
        SupervisorRequest("route_status", route_request_id=route_id),
        ConversationMemory(),
    )
    assert result.route_request_id == route_id
    assert {"route_access_token", "route_candidates", "legs", "path"}.isdisjoint(agent.check_status(route_id).evidence)
    assert "synthetic-hidden-candidate" not in result.answer and "synthetic-unused-token" not in result.answer
    assert len(routes.kakao.queries) == 1


@pytest.mark.parametrize("blocking_s", [8.2, 10.2])
def test_P11_kakao_blocking_decision_preserves_general_route_after_completion(
    routes: Routes, monkeypatch: pytest.MonkeyPatch, blocking_s: float,
) -> None:
    routes.tmap.error = "temporary"
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    _synthetic_nearby_facilities(monkeypatch)
    # Shorten the Kakao and overall deadlines while leaving response headroom.
    # The first delay crosses the sync deadline and the second crosses both.
    sync_limit = 1.6
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", sync_limit)
    monkeypatch.setattr(real_routes, "_KAKAO_SYNC_WAIT_S", sync_limit)
    monkeypatch.setattr(real_routes, "_REQUEST_LIMIT_S", 1.8)
    entered, released, finished = Event(), Event(), Event()
    map_facilities = route_nearby_crowd._map_facilities

    def blocked(points):
        entered.set()
        try:
            released.wait(0.8 + blocking_s / 10)
            return map_facilities(points)
        finally:
            finished.set()

    monkeypatch.setattr(route_nearby_crowd, "_map_facilities", blocked)
    started = time.monotonic()
    try:
        response = routes.client.post(_RETURN, json={**_BODY, "request_id": f"blocked-{blocking_s}"})
        assert time.monotonic() - started < sync_limit
        assert entered.is_set() and not finished.is_set()
        body = _body(response, 200)
        assert body["provider"] == "kakao" and body["route_status"] == "ready"
        assert [item["candidate_id"] for item in body["route_candidates"]] == ["c1"]
        decision = body["nearby_crowd_decision"]
        assert decision["status"] == "insufficient" and decision["reason"] == "nearby_timeout"
        assert decision["diagnostics"]["stage"] == "mapping"
    finally:
        released.set()
    assert finished.wait(1)
    _assert_no_kakao_crowd_followup(routes, body, response.headers[_TOKEN])
    assert len(routes.kakao.queries) == 1


@pytest.mark.parametrize("primary_fails", [False, True])
def test_P11_slow_primary_returns_202_then_finishes_in_background(
    routes: Routes, primary_fails: bool
) -> None:
    routes.tmap.gate = Event()
    if primary_fails:
        routes.tmap.error = "temporary"
    queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
    assert queued == {
        "route_request_id": queued["route_request_id"], "route_status": "queued",
        "status_url": f"{_RETURN}/{queued['route_request_id']}",
        "route_access_token": queued["route_access_token"], "retry_after_s": 2, "is_mock": False,
    }
    assert _poll(routes, queued)["route_status"] == "processing"
    routes.tmap.gate.set()
    routes.finish(queued["route_request_id"])
    final = _poll(routes, queued)
    assert "route_access_token" not in final
    if primary_fails:
        assert final["route_status"] == "unavailable"
        assert final["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
        assert final["error"]["retryable"] is True
    else:
        assert final["route_status"] == "ready"
        assert final["provider"] == "tmap"
    assert not routes.kakao.queries
    assert routes.quota.calls == ["tmap"]
    assert _body(routes.client.post(_RETURN, json=_BODY), 202) == queued


def test_P11_secondary_in_flight_at_202_is_never_replayed(
    routes: Routes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.2)
    routes.tmap.error = "temporary"
    routes.kakao.gate = Event()
    queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
    assert routes.kakao.entered.is_set()
    routes.kakao.gate.set()
    routes.finish(queued["route_request_id"])
    final = _poll(routes, queued)
    assert final["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert "route_candidates" not in final
    assert not routes.service._cache and not routes.service._flights


def test_P11_overall_deadline_times_out_and_releases_flight(
    routes: Routes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.1)
    monkeypatch.setattr(real_routes, "_REQUEST_LIMIT_S", 0.3)
    monkeypatch.setattr(real_routes, "_FLIGHT_LIMIT_S", 0.6)
    routes.tmap.gate = Event()
    queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
    routes.finish(queued["route_request_id"])
    failed = _poll(routes, queued)
    assert failed["route_status"] == "timed_out"
    assert failed["error"]["code"] == "ROUTE_TIMEOUT"
    assert failed["error"]["retryable"] is True
    assert not routes.kakao.queries

    async def wait_for_flight_expiry() -> None:
        flight, = routes.service._flights.values()
        await asyncio.wait_for(asyncio.shield(flight), timeout=2)

    assert routes.client.portal is not None
    routes.client.portal.call(wait_for_flight_expiry)
    assert not routes.service._flights
    assert not routes.service._cache
    routes.tmap.gate.set()
    retry = _body(routes.client.post(_RETURN, json={**_BODY, "request_id": "real-route-02"}), 200)
    assert retry["route_status"] == "ready"
    assert len(routes.tmap.queries) == 2


def test_P11_expiry_removes_shared_tmap_body_for_all_ids(routes: Routes) -> None:
    routes.tmap.gate = Event()
    try:
        queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
    finally:
        routes.tmap.gate.set()
    routes.finish(queued["route_request_id"])
    routes.clock.now += timedelta(seconds=30)
    body = {**_BODY, "request_id": "real-route-02"}
    _body(routes.client.post(_RETURN, json=body), 200)
    assert len(routes.tmap.queries) == 1
    cached, = routes.service._cache.values()

    routes.clock.now += timedelta(seconds=31)
    expired = _poll(routes, queued)
    assert expired["route_status"] == "unavailable"
    assert expired["completed_valid_route"] is False
    assert expired["error"]["code"] == "ROUTE_RESULT_EXPIRED"
    assert expired["error"]["retryable"] is True
    assert expired["error"]["message"] == "경로가 만료됐어요. 다시 조회해 주세요."
    assert "route_candidates" not in expired
    assert cached.result is None
    assert not routes.service._cache

    _body(routes.client.post(_RETURN, json={**body, "request_id": "real-route-03"}), 200)
    assert len(routes.tmap.queries) == 2
    assert _body(routes.client.post(_RETURN, json=body), 200)["error"]["code"] == "ROUTE_RESULT_EXPIRED"


@pytest.mark.parametrize("result_state", ["missing", "purged-at-23h"])
def test_a05_db_ready_coverage_and_result_expiry(
    routes: Routes, monkeypatch: pytest.MonkeyPatch, result_state: str,
) -> None:
    routes.tmap.gate = Event()
    try:
        queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
    finally:
        routes.tmap.gate.set()
    routes.finish(queued["route_request_id"])

    class StoredRoute:
        result = {"queried_at": routes.clock.now, "purged_at": None, "candidates": [], "evidence": {}}

        def lookup(self, direction, route_id, token, now):
            assert direction == "return"
            assert route_id == queued["route_request_id"]
            assert hmac.compare_digest(token, queued["route_access_token"])
            return {
                "status": "ready",
                "completed_at": routes.clock.now,
                "error_detail": None,
                "festival_id": "fst_000001",
                "festival_lat": 37.5759,
                "festival_lng": 126.9768,
                "region_code": "SEOUL",
                "origin_type": "festival",
                "destination_type": "user",
                "travel_mode": "transit",
                "route_preference": "fastest",
                "constraints": {},
            }, self.result

    store = StoredRoute()
    monkeypatch.setattr(routes.service, "_store", store)
    ready = _poll(routes, queued)
    assert ready["route_status"] == "ready"
    assert ready["coverage"] == {"scope": "national", "region_code": "SEOUL", "supported": True}
    assert "route_access_token" not in ready

    store.result = (
        {"queried_at": routes.clock.now - timedelta(hours=23), "purged_at": routes.clock.now}
        if result_state == "purged-at-23h" else None
    )
    restored = _poll(routes, queued)
    assert restored["route_status"] == "unavailable"
    assert restored["completed_valid_route"] is False
    assert restored["error"] == {
        "code": "ROUTE_RESULT_EXPIRED",
        "message": "경로 보관 시간이 지났어요. 새 경로를 다시 요청해 주세요.",
        "retryable": False,
    }
    assert "route_candidates" not in restored


def test_a3_memory_expiry_removes_raw_places_from_all_cached_requests(
    routes: Routes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin_query, destination_query = "synthetic-private-origin", "synthetic-private-destination"
    origin, destination = (37.123412, 126.789112), (37.234512, 126.876512)
    places = {
        origin_query: (*origin, origin_query),
        destination_query: (*destination, destination_query),
    }
    monkeypatch.setattr(routes.kakao, "search_place", places.__getitem__)
    body = {
        **_BODY,
        "origin": {"lat": origin[0], "lng": origin[1]},
        "destination": {"query": destination_query},
    }
    cached_body = {
        **_BODY,
        "request_id": "privacy-cache-reuse",
        "origin": {"query": origin_query},
        "destination": {"lat": destination[0], "lng": destination[1]},
    }
    first = _body(routes.client.post(_RETURN, json=body), 200)
    second = _body(routes.client.post(_RETURN, json=cached_body), 200)
    assert first["origin"]["label"] == "37.123412,126.789112"
    assert first["destination"]["label"] == destination_query
    assert second["origin"]["label"] == origin_query
    assert second["destination"]["label"] == "37.234512,126.876512"
    assert len(routes.tmap.queries) == 1

    routes.clock.now += timedelta(seconds=60)
    replay = _body(routes.client.post(_RETURN, json=body), 200)
    assert replay["route_request_id"] == first["route_request_id"]
    assert replay["error"]["code"] == "ROUTE_RESULT_EXPIRED"
    assert not routes.service._cache and not routes.service._flights
    markers = ("37.1234", "126.7891", "37.2345", "126.8765", origin_query, destination_query)
    for record in (*routes.service._records.values(), *routes.service._request_keys.values()):
        retained = json.dumps(asdict(record), default=str)
        if any(raw in retained for raw in markers):
            pytest.fail("만료된 메모리 요청에 장소 원문이 남았습니다.", pytrace=False)

    assert _body(routes.client.post(_RETURN, json=cached_body), 200)["error"]["code"] == "ROUTE_RESULT_EXPIRED"
    assert routes.client.post(_RETURN, json={**body, "travel_mode": "walk"}).status_code == 409


@pytest.mark.parametrize("lane_key", ["Lane", "lane"])
def test_P13_tmap_all_candidates_running(
    routes: Routes, monkeypatch: pytest.MonkeyPatch, lane_key: str
) -> None:
    monkeypatch.setenv("TMAP_APP_KEY", TEST_KEY)
    payload = json.loads((FIXTURES / "tmap_seoul.json").read_text())
    itineraries = payload["metaData"]["plan"]["itineraries"]
    alternative = deepcopy(itineraries[0])
    alternative["legs"][1].update(
        service="0",
        **{lane_key: [{"service": "1", "route": "합성예시 급행"}]},
    )
    itineraries.append(alternative)

    with Client(transport=MockTransport(lambda _: Response(200, json=payload))) as http:
        monkeypatch.setattr(routes.service, "_tmap", lambda: TmapClient(http))
        ready, _ = _finished_return(routes, routes.client.post(_RETURN, json=_BODY))

    assert ready["route_status"] == "ready"
    assert ready["completed_valid_route"] is True
    assert [candidate["candidate_id"] for candidate in ready["route_candidates"]] == ["c1", "c2"]
    assert all(candidate["service_running"] is True for candidate in ready["route_candidates"])
    assert ready["route_candidates"][1]["legs"][1]["line"] == "합성예시 급행"
    assert "운행이 끝난 구간이 있어요" not in ready["notices"]
    assert not any(
        notice.startswith("지금 운행하지 않는 노선이 있는 경로") for notice in ready["notices"]
    )
    assert routes.quota.calls == ["tmap"]


@pytest.mark.parametrize(("excluded_count", "expected_notice"), [
    (1, "지금 운행하지 않는 노선이 있는 경로 1개는 뺐어요"),
    (2, "지금 운행하지 않는 노선이 있는 경로 2개는 뺐어요"),
    (3, "운행이 끝난 구간이 있어요"),
])
def test_P13_tmap_excludes_ended_candidates(
    routes: Routes, monkeypatch: pytest.MonkeyPatch, excluded_count: int, expected_notice: str,
) -> None:
    monkeypatch.setenv("TMAP_APP_KEY", TEST_KEY)
    payload = json.loads((FIXTURES / "tmap_seoul.json").read_text())
    itineraries = payload["metaData"]["plan"]["itineraries"]
    itineraries.extend([deepcopy(itineraries[0]), deepcopy(itineraries[0])])
    for itinerary in itineraries[:excluded_count]:
        itinerary["legs"][1].update(service=0, Lane=[{"service": 0}])

    with Client(transport=MockTransport(lambda _: Response(200, json=payload))) as http:
        monkeypatch.setattr(routes.service, "_tmap", lambda: TmapClient(http))
        result, _ = _finished_return(routes, routes.client.post(_RETURN, json=_BODY))
        replay, _ = _finished_return(routes, routes.client.post(_RETURN, json=_BODY))

    assert routes.quota.calls == ["tmap"]
    assert not routes.kakao.queries
    assert expected_notice in result["notices"]
    if excluded_count == 3:
        assert result["route_status"] == "unavailable"
        assert result["completed_valid_route"] is False
        assert result["error"] == {
            "code": "ROUTE_NO_RESULT", "message": "지금은 대중교통으로 갈 수 없어요", "retryable": False,
        }
        assert result["notices"] == [result["error"]["message"], expected_notice]
        assert "route_candidates" not in result
        assert not routes.service._cache
    else:
        assert result["route_status"] == "ready"
        assert result["completed_valid_route"] is True
        assert "운행이 끝난 구간이 있어요" not in result["notices"]
        candidates = result["route_candidates"]
        assert [candidate["candidate_id"] for candidate in candidates] == [
            f"c{index}" for index in range(excluded_count + 1, 4)
        ]
        assert all(candidate["service_running"] is True for candidate in candidates)
    assert replay == result
    assert "route_access_token" not in result


def test_P13_tmap_logs_ended_lines_without_raw_route_data(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("TMAP_APP_KEY", TEST_KEY)
    caplog.set_level(logging.DEBUG)
    payload = json.loads((FIXTURES / "tmap_seoul.json").read_text())
    itineraries = payload["metaData"]["plan"]["itineraries"]
    running, = itineraries
    ended, unnamed = deepcopy(running), deepcopy(running)
    itineraries.extend([ended, unnamed])
    bus = ended["legs"][1]
    bus.update(service=0, route="간선:N26")
    ended["legs"].extend([
        dict(bus, mode="SUBWAY", route=" ", line="합성예시 2호선\n급행"),
        deepcopy(running["legs"][1]),
    ])
    unnamed["legs"][1].update(service=0, route=None)
    unnamed["legs"].append(dict(bus, route=TEST_KEY))

    with Client(transport=MockTransport(lambda _: Response(200, json=payload))) as http:
        TmapClient(http).query(QUERY)

    assert [(level, message) for name, level, message in caplog.record_tuples if name == "api.providers.tmap"] == [
        (logging.INFO, "TMAP 운행 안 함 후보 제외: 3개 중 2개 — [bus 간선:N26, subway 합성예시 2호선 급행]"),
        (logging.INFO, "TMAP 운행 안 함 후보 제외: 3개 중 2개 — [bus 알 수 없음, bus [가림]]"),
    ]
    for raw_value in (TEST_KEY, *map(str, (*QUERY.origin, *QUERY.destination)), "126.990844", "37.56455"):
        assert raw_value not in caplog.text


def test_P14_tmap_service_ended_after_202(
    routes: Routes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.2)
    monkeypatch.setenv("TMAP_APP_KEY", TEST_KEY)
    payload = json.loads((FIXTURES / "tmap_seoul.json").read_text())
    payload["metaData"]["plan"]["itineraries"][0]["legs"][1]["service"] = 0
    gate = Event()

    def handler(_: Request) -> Response:
        assert gate.wait(2)
        return Response(200, json=payload)

    with Client(transport=MockTransport(handler)) as http:
        monkeypatch.setattr(routes.service, "_tmap", lambda: TmapClient(http))
        try:
            queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
        finally:
            gate.set()
        routes.finish(queued["route_request_id"])
        final = _poll(routes, queued)

    assert final["route_status"] == "unavailable"
    assert final["completed_valid_route"] is False
    assert final["error"] == {
        "code": "ROUTE_NO_RESULT", "message": "지금은 대중교통으로 갈 수 없어요", "retryable": False,
    }
    assert final["notices"] == ["지금은 대중교통으로 갈 수 없어요", "운행이 끝난 구간이 있어요"]
    assert "route_candidates" not in final
    assert routes.quota.calls == ["tmap"]
    assert not routes.kakao.queries


def test_P14_kakao_last_service_unknown_in_sync_response(
    routes: Routes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KAKAO_REST_API_KEY", TEST_KEY)
    routes.tmap.error = "no_result"
    payload = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())

    with Client(transport=MockTransport(lambda _: Response(200, json=payload))) as http:
        monkeypatch.setattr(routes.service, "_kakao", lambda: KakaoClient(http))
        ready = _body(routes.client.post(_RETURN, json=_BODY), 200)
        replay = _body(routes.client.post(_RETURN, json=_BODY), 200)

    assert routes.quota.calls == ["tmap", "kakao"]
    assert ready["route_status"] == "ready"
    assert ready["provider_tier"] == "secondary"
    candidate, = ready["route_candidates"]
    assert candidate["service_running"] is None
    assert "막차 확인 불가" in ready["notices"]
    # 제공되지 않은 첫·끝 도보를 직선 거리로 만들어 표시하지 않는다.
    assert candidate["walk_m"] is None
    assert candidate["walk_m_scope"] == "provided_segments_only"
    assert "도보 약" not in candidate["accessibility_reason"]
    assert replay["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert "route_candidates" not in replay
    assert not routes.service._cache
