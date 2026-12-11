import json
import traceback
from copy import deepcopy
from typing import Any

import httpx2
import pytest

from api.providers.kakao import KakaoClient, _leg
from datetime import datetime

from api.providers.route_base import KST, ErrorKind, ProviderError, RouteQuery
from . import FIXTURES, QUERY, TEST_KEY


@pytest.fixture(autouse=True)
def set_test_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAKAO_REST_API_KEY", TEST_KEY)


def test_P5_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KAKAO_REST_API_KEY")
    with pytest.raises(ProviderError) as caught:
        KakaoClient()
    assert caught.value.kind == "config"
    assert caught.value.provider == "kakao"


def test_bus_leg_preserves_only_valid_supplier_distance():
    step = {"properties": {"type": "BUS", "time": 300, "distance": 2255,
                            "vehicles": [{"name": "3412"}]},
            "path": {"points": [[127.0, 37.5], [127.001, 37.5]]}}
    assert _leg(step)["distance_m"] == 2255
    for invalid in (None, 0, -1, float("nan"), "2255", True):
        step["properties"]["distance"] = invalid
        assert "distance_m" not in _leg(step)


@pytest.mark.parametrize(
    ("status", "payload", "kind"),
    [
        (401, json.loads((FIXTURES / "kakao_error_key.json").read_text()), "config"),
        (403, {}, "config"),
        (400, {"code": -10}, "quota"),
        (429, {}, "quota"),
        (200, {"status": "NO_RESULTS"}, "no_result"),
        (200, {"status": "STARTNODES_NULL"}, "no_result"),
        (200, {"status": "ENDNODES_NULL"}, "no_result"),
        (200, {"status": "EQUAL_POINTS"}, "no_result"),
        (200, {"status": "INVALID_REQUEST"}, "bad_request"),
        (503, {"status": "INVALID_REQUEST"}, "temporary"),
    ],
)
def test_P5_request_and_error_mapping(
    status: int, payload: dict[str, Any], kind: ErrorKind
) -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "dapi.kakao.com"
        assert request.url.path == "/v2/routing/publictraffic"
        assert dict(request.url.params) == {
            "start_x": "126.9905", "start_y": "37.5668",
            "end_x": "126.9844", "end_y": "37.5456",
        }
        assert request.headers["Authorization"] == f"KakaoAK {TEST_KEY}"
        assert request.extensions["timeout"] == dict.fromkeys(("connect", "read", "write", "pool"), 3.0)
        return httpx2.Response(status, json={**payload, "message": TEST_KEY})

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        client = KakaoClient(http)
        with pytest.raises(ProviderError) as caught:
            client.query(QUERY)
    assert caught.value.kind == kind
    assert calls == 1
    assert TEST_KEY not in repr(client)
    assert TEST_KEY not in caught.value.detail


@pytest.mark.parametrize(
    ("error", "kind"), [(httpx2.ReadTimeout, "timeout"), (httpx2.ConnectError, "temporary")]
)
def test_P5_transport_error_without_retry(
    error: type[httpx2.RequestError], kind: ErrorKind
) -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        raise error(TEST_KEY, request=request)

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        with pytest.raises(ProviderError) as caught:
            KakaoClient(http).query(QUERY)
    assert caught.value.kind == kind
    assert calls == 1
    assert TEST_KEY not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize(("city", "mode"), [("seoul", "bus"), ("busan", "subway")])
def test_P6_normalizes_synthetic_routes(city: str, mode: str) -> None:
    body = json.loads((FIXTURES / f"kakao_transit_{city}.json").read_text())
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        return httpx2.Response(200, json=body)

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        client = KakaoClient(http)
        result = client.query(QUERY)
        body["routes"] *= 4
        multiple = client.query(QUERY)
    assert calls == ["/v2/routing/publictraffic"] * 2
    candidate, = result.candidates
    assert [entry["candidate_id"] for entry in multiple.candidates] == ["c1", "c2", "c3", "c4"]
    if city == "seoul":
        assert candidate["walk_m"] is None
        assert candidate["walk_m_scope"] == "provided_segments_only"
    assert candidate["service_running"] is None
    assert result.notices == [
        "2차 공급원(카카오맵) 결과예요. 이 결과는 저장하지 않아 다시 보려면 새로 조회해야 해요.",
        "첫·끝 도보 경로선이 없을 수 있어요. 표시된 도보 거리는 카카오가 제공한 구간만 포함해요",
        "막차 확인 불가",
    ]
    assert candidate["mode_evidence"] == {
        "bus_crowding": {"status": "unsupported", "reason": "2차 공급원은 버스 혼잡 근거를 주지 않아요"}
    }
    raw_route = body["routes"][0]
    props = raw_route["properties"]
    assert candidate["duration_min"] == (18 if city == "seoul" else 20)
    assert candidate["distance_m"] == props["totalDistance"]
    assert candidate["transfers"] == props["transfers"]
    assert candidate["fare_krw"] == props["fare"]["value"]
    leg = candidate["legs"][0]
    raw_step = raw_route["steps"][0]
    leg_props = raw_step["properties"]
    lng, lat = raw_step["path"]["points"][0]
    assert leg["path"][0] == [lat, lng]
    assert all(33 <= lat <= 39 and 124 <= lng <= 132 for lat, lng in leg["path"])
    assert leg["mode"] == mode
    assert leg["duration_min"] == 11
    assert leg["line"] == leg_props["vehicles"][0]["name"]
    assert leg["stops"][0] == {"name": leg_props["stops"][0]["name"]}


def test_P6_accepts_range_fare_and_walking_steps() -> None:
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    body["routes"] = [deepcopy(body["routes"][0]) for _ in range(3)]
    third = body["routes"][2]
    third["properties"]["fare"] = {"min": 1500, "max": 1900}
    third["steps"][0]["properties"]["type"] = "WALKING"

    with httpx2.Client(transport=httpx2.MockTransport(
        lambda _: httpx2.Response(200, json=body)
    )) as http:
        candidates = KakaoClient(http).query(QUERY).candidates

    assert [candidate["candidate_id"] for candidate in candidates] == ["c1", "c2", "c3"]
    assert candidates[2]["fare_krw"] is None
    assert candidates[2]["legs"][0]["mode"] == "walk"
    assert candidates[2]["walk_m"] >= third["steps"][0]["properties"]["distance"]
    assert candidates[2]["walk_m_scope"] == "whole_route"


def test_P6_partial_walk_distance_keeps_missing_access_scope() -> None:
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    route = body["routes"][0]
    middle = deepcopy(route["steps"][0])
    middle["properties"]["type"] = "WALKING"
    middle["properties"]["distance"] = 320
    route["steps"].append(middle)
    with httpx2.Client(transport=httpx2.MockTransport(
        lambda _: httpx2.Response(200, json=body)
    )) as http:
        candidate = KakaoClient(http).query(QUERY).candidates[0]
    assert candidate["walk_m"] == 320
    assert candidate["walk_m_scope"] == "provided_segments_only"


def test_P6_skips_malformed_route_without_losing_valid_candidates() -> None:
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    body["routes"] = [deepcopy(body["routes"][0]) for _ in range(4)]
    del body["routes"][0]["properties"]["totalTime"]

    with httpx2.Client(transport=httpx2.MockTransport(
        lambda _: httpx2.Response(200, json=body)
    )) as http:
        candidates = KakaoClient(http).query(QUERY).candidates

    assert [candidate["candidate_id"] for candidate in candidates] == ["c1", "c2", "c3"]
    assert len(candidates) == 3


def test_P7_search_place_preserves_label_and_queries_every_time() -> None:
    label = " 예시 장소 "
    documents = iter([
        [{"place_name": "공급원 이름", "x": "126.9", "y": "37.5", "address_name": "예시 주소"}],
        [],
    ])

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        assert str(request.url.copy_with(query=None)) == "https://dapi.kakao.com/v2/local/search/keyword.json"
        assert dict(request.url.params) == {"query": label, "size": "1"}
        assert request.headers["Authorization"] == f"KakaoAK {TEST_KEY}"
        return httpx2.Response(200, json={"documents": next(documents)})

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        client = KakaoClient(http)
        assert client.search_place(label) == (37.5, 126.9, label)
        with pytest.raises(ProviderError) as caught:
            client.search_place(label)
    assert caught.value.kind == "no_result"


def test_keeps_all_routes_up_to_twenty_from_one_request() -> None:
    """카카오가 준 경로(서울 예: 14개)를 버리지 않고 최대 20개까지 비교 대상으로 남긴다."""
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    calls = 0

    def handler(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(200, json=body)

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        client = KakaoClient(http)
        body["routes"] = [deepcopy(body["routes"][0]) for _ in range(14)]
        fourteen = client.query(QUERY).candidates
        body["routes"] = [deepcopy(body["routes"][0]) for _ in range(25)]
        capped = client.query(QUERY).candidates

    assert calls == 2
    assert len(fourteen) == 14
    assert [candidate["candidate_id"] for candidate in capped] == [f"c{i}" for i in range(1, 21)]


def test_reported_transfer_walk_excludes_missing_access_walks() -> None:
    """환승 도보만 제공되면 첫·끝 도보의 거리와 시간은 만들어 넣지 않는다."""
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    route = body["routes"][0]
    bus = route["steps"][0]
    walk = deepcopy(bus)
    walk["properties"] = {"type": "WALKING", "time": 120, "distance": 80, "stops": []}
    walk["path"] = {"points": [bus["path"]["points"][-1], bus["path"]["points"][-1]]}
    second = deepcopy(bus)
    route["steps"] = [bus, walk, second]

    with httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        candidate, = KakaoClient(http).query(QUERY).candidates

    assert candidate["walk_m"] == 80
    assert candidate["walk_m_scope"] == "provided_segments_only"
    assert [leg["mode"] for leg in candidate["legs"]] == ["bus", "walk", "bus"]


def test_missing_walk_step_stays_unknown_without_path_points() -> None:
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    body["routes"][0]["steps"][0]["path"] = {"points": []}

    with httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        candidate, = KakaoClient(http).query(QUERY).candidates

    assert candidate["walk_m"] is None


def _routes_with_bus_names(*names: str) -> dict[str, Any]:
    body = json.loads((FIXTURES / "kakao_transit_seoul.json").read_text())
    template = body["routes"][0]
    body["routes"] = []
    for name in names:
        route = deepcopy(template)
        route["steps"][0]["properties"]["vehicles"] = [{"name": name, "type": "버스"}]
        body["routes"].append(route)
    return body


def _query_at(hour: int, minute: int = 0) -> RouteQuery:
    return RouteQuery(QUERY.origin, QUERY.destination, datetime(2026, 12, 3, hour, minute, tzinfo=KST))


@pytest.mark.parametrize("night_name", ["N73(심야)", "N13", "9403(심야)"])
def test_daytime_excludes_night_only_bus_routes_with_notice(night_name: str) -> None:
    """카카오는 출발 시각을 몰라 낮에도 심야버스 경로를 섞어 준다. 확실한 낮(06~22시)에는 뺀다."""
    body = _routes_with_bus_names("421", night_name, "7011")
    with httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        result = KakaoClient(http).query(_query_at(13, 10))

    assert [leg["line"] for candidate in result.candidates for leg in candidate["legs"]] == ["421", "7011"]
    assert [candidate["candidate_id"] for candidate in result.candidates] == ["c1", "c3"]
    assert result.notices[-1] == "지금 운행하지 않는 심야버스 경로 1개는 뺐어요"


@pytest.mark.parametrize(("hour", "minute"), [(23, 30), (2, 0), (5, 59), (22, 0)])
def test_night_or_boundary_time_keeps_night_bus_routes(hour: int, minute: int) -> None:
    body = _routes_with_bus_names("421", "N73(심야)")
    with httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        result = KakaoClient(http).query(_query_at(hour, minute))

    assert len(result.candidates) == 2
    assert not any("심야버스" in notice for notice in result.notices)


def test_daytime_keeps_routes_when_every_route_is_night_only() -> None:
    """전부 심야 노선이면 운행 여부 판단 근거가 부족하므로 지우지 않는다."""
    body = _routes_with_bus_names("N73(심야)", "N13")
    with httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        result = KakaoClient(http).query(_query_at(13))

    assert len(result.candidates) == 2
    assert not any("심야버스" in notice for notice in result.notices)


def test_regular_bus_names_with_n_inside_are_not_night_buses() -> None:
    body = _routes_with_bus_names("6411", "마포09", "NB1")
    with httpx2.Client(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        result = KakaoClient(http).query(_query_at(13))

    assert len(result.candidates) == 3
