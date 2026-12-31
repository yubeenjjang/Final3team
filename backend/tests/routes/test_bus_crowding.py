import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import httpx2
import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.providers import bus_crowding as seoul_bus, subway_last_train
from api.providers.festival_source import FestivalSource
from api.providers.route_base import KST
from api.providers.transit_arrivals import seoul_bus_crowding
from api.repositories import festival_info
from api.services import bus_crowding, real_festival_info
from tests.routes.test_p9_real_routes import FakeProvider, routes  # noqa: F401

_FIXTURES = Path(__file__).resolve().parents[3] / "Docs" / "Step 2" / "evidence" / "responses"
RETURN = "/api/v1/routes/return"
TOKEN = "X-Route-Access-Token"
BODY = {"request_id": "test-bus-crowding", "festival_id": "fst_000001", "destination": {"lat": 37.58, "lng": 126.92}}
_KEY = "synthetic-key-for-log-test"
_LAT, _LNG = 37.59, 126.91
_AREA = {"crowd_areas": [], "traffic_incidents": []}
_UPSTREAM = "seoul_bus_15000314"
_UNKNOWN_LAST_BUS = {"status": "unknown", "source": _UPSTREAM, "departures": []}


def _fixture(suffix):
    return json.loads((_FIXTURES / f"2026-11-19_seoul-bus_{suffix}.json").read_text(encoding="utf-8"))


def _items(rows):
    return {"msgHeader": {"headerCd": "0", "itemCount": 0}, "msgBody": {"itemList": rows}}


@dataclass
class BusRouteProvider(FakeProvider):
    following: str = "신흥시장"
    line: str = "간선:７５３번"
    lat: float = _LAT

    def query(self, query):
        result = super().query(query)
        candidate = result.candidates[0]
        candidate["legs"] = [
            {"mode": "walk"},
            {"mode": "bus", "line": self.line, "stops": [
                {"id": "121670", "name": "응암역 · 신사오거리 ", "lat": self.lat, "lng": _LNG},
                {"id": "765432", "name": self.following},
            ]},
        ]
        result.candidates.append(deepcopy(candidate))
        result.candidates[1]["candidate_id"] = "c2"
        # 선택하지 않은 후보의 외부 조회가 있었는지 구별할 수 있게 만든다.
        result.candidates[1]["legs"][1]["stops"][0]["lat"] = self.lat + 0.003
        return result


@pytest.fixture
def source(monkeypatch, tmp_path):
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    monkeypatch.delenv("SEOUL_BUS_LOCATION_API_KEY", raising=False)
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", _KEY)
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))
    calls = []
    clock = [0.0]
    position = {
        "arsId": "12167", "stationId": "111000079", "stationNm": "응암역.신사오거리",
        "gpsY": str(_LAT), "gpsX": str(_LNG),
    }

    def setup(case, *, delay=0, last_time="20261216222900", now=lambda: datetime(2026, 12, 16, 22, tzinfo=KST)):
        route = _fixture("100100118")
        route_rows = route["msgBody"]["itemList"]
        route_rows[14].update(busType1="1", isLast1=0, busType2=0, isLast2="1", lastTm=last_time)
        route_rows[15]["lastTm"] = "20261216223000"
        if case == "boarding_only":
            route_rows[14].update(
                rerdie_Div1="0", rerdie_Div2="0", busType1="2", isLast1="9", busType2="7", isLast2=None,
                lastTm="2026121600",
            )
        stations = [position]
        if case == "distance":
            position["gpsY"] = str(_LAT + 0.00031)  # 약 34m
        if case == "duplicate":
            stations.append({**position, "arsId": "12178", "stationId": "111000090"})
            route_rows.extend([
                {**route_rows[14], "arsId": "12178", "stId": "111000090", "staOrd": "201"},
                {**route_rows[15], "staOrd": "202"},
            ])

        async def respond(request):
            name = request.url.path.rsplit("/", 1)[1]
            params = request.url.params
            calls.append(name)
            assert params["serviceKey"] == _KEY
            if delay:
                await asyncio.sleep(delay)
            if name == "getStationByPos":
                assert float(params["tmY"]) == _LAT and int(params["radius"]) == 30
                return httpx2.Response(200, json=_items(stations))
            if name == "getStationByUid":
                return httpx2.Response(200, json=_items([
                    {"arsId": params["arsId"], "rtNm": "753", "busRouteId": "100100118"}
                ]))
            assert name == "getArrInfoByRouteAll" and params["busRouteId"] == "100100118"
            if case == "key_error":
                return httpx2.Response(403, json=_fixture("오류-키오류"))
            return httpx2.Response(200, json=route)

        client = FestivalSource(transport=httpx2.MockTransport(respond), now=now, clock=lambda: clock[0])
        monkeypatch.setattr(bus_crowding, "get_client", lambda: client)
        return calls, clock

    return setup


def evidence(body, index=0):
    return body["route_candidates"][index]["mode_evidence"]["bus_crowding"]


def boarding(body, index=0):
    return body["route_candidates"][index]["mode_evidence"]["boarding_info"]


def test_only_valid_crowding_code_is_returned_per_arrival():
    reading = {"rerdie_Div1": "4", "reride_Num1": "5", "rerdie_Div2": "0", "reride_Num2": "4"}
    assert seoul_bus_crowding(reading, 1) == "혼잡"
    assert seoul_bus_crowding(reading, 2) is None
    assert seoul_bus_crowding({**reading, "reride_Num1": "0"}, 1) is None


@pytest.mark.parametrize(("stamp", "clock", "next_day"), [
    ("20261216222900", "22:29", False), ("20261217011600", "01:16", True),
    ("202612170117", "01:17", True), ("202612162446", "00:46", True),
    ("2026121600", None, None), ("00000000000000", None, None), ("20261216226000", None, None),
    ("20261216222999", None, None), ("invalid", None, None), ("", None, None),
    ("20261215222900", None, None), ("20261218011600", None, None), ("202612172446", None, None),
])
def test_bus_last_time_formats(stamp, clock, next_day):
    result = seoul_bus._last_departure(stamp, date(2026, 12, 16))
    if clock is None:
        assert result is None
    else:
        assert asdict(result) == {"departs_at": clock, "next_day": next_day, "destination": None}


def test_selected_route_uses_shared_festival_source_cache():
    assert bus_crowding.get_client() is real_festival_info.get_service().source


@pytest.mark.parametrize(("case", "expected_calls"), [
    ("direction", 3), ("distance", 1), ("duplicate", 4), ("line", 2), ("key_error", 3),
])
def test_selection_with_no_unique_crowding_keeps_route(routes, monkeypatch, source, caplog, case, expected_calls):
    calls, _ = source(case)
    tmap = BusRouteProvider(
        "tmap", routes.clock,
        following="역촌초등학교" if case == "direction" else "신흥시장",
        line="999" if case == "line" else "753",
    )
    monkeypatch.setattr(routes.tmap, "query", tmap.query)
    with caplog.at_level(logging.DEBUG):
        ready = routes.client.post(RETURN, json=BODY)
        assert ready.status_code == 200 and calls == []
        response = routes.client.get(
            f"{RETURN}/{ready.json()['route_request_id']}",
            headers={TOKEN: ready.headers[TOKEN]}, params={"candidate_id": "c1"},
        )
    body = response.json()
    assert response.status_code == 200 and body["route_status"] == "ready"
    assert evidence(body)["status"] == ("failed" if case == "key_error" else "unknown")
    assert boarding(body)["legs"] == [{
        "leg_index": 1, "mode": "bus", "status": "unknown", "source": _UPSTREAM, "arrivals": [],
        "last_service": _UNKNOWN_LAST_BUS,
    }]
    assert len(calls) == expected_calls
    assert _KEY not in caplog.text and "serviceKey=" not in caplog.text
    assert "정상적으로 처리되었습니다." not in caplog.text


def test_sync_selection_enriches_only_selected_candidate_and_caches_60_seconds(routes, monkeypatch, source):
    calls, clock = source("success", delay=0.01)
    monkeypatch.setattr(routes.tmap, "query", BusRouteProvider("tmap", routes.clock).query)
    ready = routes.client.post(RETURN, json=BODY, headers={"Origin": "http://localhost:5173"})
    assert ready.status_code == 200 and calls == []
    assert all("boarding_info" not in candidate["mode_evidence"] for candidate in ready.json()["route_candidates"])
    assert TOKEN in ready.headers["Access-Control-Expose-Headers"]
    assert "no-store" in ready.headers["Cache-Control"]
    route_id = ready.json()["route_request_id"]
    url = f"{RETURN}/{route_id}"
    params = {"candidate_id": "c1"}
    headers = {TOKEN: ready.headers[TOKEN]}
    assert routes.client.get(url, params=params).status_code == 401
    assert routes.client.get(url, headers={TOKEN: "wrong-token"}, params=params).status_code == 403
    assert routes.client.get(url, headers=headers, params={"candidate_id": "c9"}).status_code == 404
    assert routes.client.get(url, headers=headers, params={"candidate_id": "invalid"}).status_code == 422
    assert routes.client.get(url, headers=headers).json()["route_candidates"] == ready.json()["route_candidates"]
    assert calls == []

    with ThreadPoolExecutor(max_workers=2) as pool:
        selections = [pool.submit(routes.client.get, url, headers=headers, params=params) for _ in range(2)]
        selected, concurrent = [selection.result() for selection in selections]
    assert concurrent.json() == selected.json()
    assert selected.status_code == 200 and "no-store" in selected.headers["Cache-Control"]
    body = selected.json()
    assert body["traffic_incidents_reference"]["status"] == "unsupported"
    fetched_at = evidence(body)["legs"][0]["fetched_at"]
    assert fetched_at is not None
    assert evidence(body) == {
        "status": "available", "source": _UPSTREAM, "is_mock": False,
        "legs": [{"leg_index": 1, "status": "available", "fetched_at": fetched_at, "arrivals": [
            {"arrival_order": 1, "crowding": "보통"}, {"arrival_order": 2, "crowding": "여유"},
        ]}],
    }
    assert boarding(body) == {
        "status": "available", "is_mock": False,
        "legs": [{"leg_index": 1, "mode": "bus", "status": "available", "source": _UPSTREAM, "arrivals": [
            {"arrival_order": 1, "bus_type": "low_floor", "is_last": False},
            {"arrival_order": 2, "bus_type": "general", "is_last": True},
        ], "last_service": {"status": "available", "source": _UPSTREAM, "departures": [
            {"departs_at": "22:29", "next_day": False, "destination": None},
        ]}}],
    }
    assert body["route_candidates"][1] == ready.json()["route_candidates"][1]
    assert all(candidate["area_evidence"] == _AREA for candidate in body["route_candidates"])
    assert routes.client.get(url, headers=headers).json()["route_candidates"] == ready.json()["route_candidates"]
    clock[0] = 59.9
    assert evidence(routes.client.get(url, headers=headers, params=params).json()) == evidence(body)
    assert len(calls) == 3
    clock[0] = 60
    refreshed = evidence(routes.client.get(url, headers=headers, params=params).json())
    assert refreshed["legs"][0]["arrivals"] == evidence(body)["legs"][0]["arrivals"]
    # The source fixture freezes wall time; refreshed calls prove TTL expiry.
    assert refreshed["legs"][0]["fetched_at"] == fetched_at
    assert len(calls) == 6


def test_bus_last_time_uses_current_service_day_on_both_sides_of_four(routes, monkeypatch, source):
    now = [datetime(2026, 12, 17, 3, 59, 59, tzinfo=KST)]
    calls, clock = source("success", last_time="20261217011600", now=lambda: now[0])
    monkeypatch.setattr(routes.tmap, "query", BusRouteProvider("tmap", routes.clock).query)
    ready = routes.client.post(RETURN, json=BODY)
    url = f"{RETURN}/{ready.json()['route_request_id']}"
    headers = {TOKEN: ready.headers[TOKEN]}

    def last_service():
        response = routes.client.get(url, headers=headers, params={"candidate_id": "c1"})
        assert response.status_code == 200
        return boarding(response.json())["legs"][0]["last_service"]

    departure = {"departs_at": "01:16", "destination": None}
    assert last_service() == {
        "status": "available", "source": _UPSTREAM, "departures": [{**departure, "next_day": True}],
    }
    now[0] += timedelta(seconds=1)
    clock[0] += 1
    assert last_service() == {
        "status": "available", "source": _UPSTREAM, "departures": [{**departure, "next_day": False}],
    }
    assert calls == ["getStationByPos", "getStationByUid", "getArrInfoByRouteAll"]


def test_boarding_data_uses_matched_row_even_without_crowding(routes, monkeypatch, source):
    calls, _ = source("boarding_only")
    monkeypatch.setattr(routes.tmap, "query", BusRouteProvider("tmap", routes.clock).query)
    ready = routes.client.post(RETURN, json=BODY)
    response = routes.client.get(
        f"{RETURN}/{ready.json()['route_request_id']}", headers={TOKEN: ready.headers[TOKEN]}, params={"candidate_id": "c1"},
    )
    body = response.json()
    assert evidence(body)["legs"] == [{"leg_index": 1, "status": "unknown", "arrivals": []}]
    assert boarding(body)["status"] == "available"
    assert boarding(body)["legs"][0]["arrivals"] == [
        {"arrival_order": 1, "bus_type": "articulated", "is_last": None},
        {"arrival_order": 2, "bus_type": None, "is_last": None},
    ]
    assert boarding(body)["legs"][0]["last_service"] == _UNKNOWN_LAST_BUS
    assert calls == ["getStationByPos", "getStationByUid", "getArrInfoByRouteAll"]


def test_timeout_preserves_route_and_next_read_can_recover(routes, monkeypatch, source):
    calls, _ = source("success", delay=0.05)
    monkeypatch.setattr(seoul_bus, "LOOKUP_TIMEOUT_S", 0.02)
    monkeypatch.setattr(routes.tmap, "query", BusRouteProvider("tmap", routes.clock).query)
    ready = routes.client.post(RETURN, json=BODY)
    url = f"{RETURN}/{ready.json()['route_request_id']}"
    headers = {TOKEN: ready.headers[TOKEN]}
    params = {"candidate_id": "c1"}
    failed = routes.client.get(url, headers=headers, params=params).json()
    assert failed["completed_valid_route"] and evidence(failed)["status"] in {"unknown", "timeout"}
    assert boarding(failed)["status"] == "unknown"
    assert boarding(failed)["legs"][0]["last_service"] == _UNKNOWN_LAST_BUS
    # A short deadline can fire before the first HTTP request is scheduled.
    assert calls in ([], ["getStationByPos"])
    monkeypatch.setattr(seoul_bus, "LOOKUP_TIMEOUT_S", 1)
    assert evidence(routes.client.get(url, headers=headers, params=params).json())["status"] == "available"


@pytest.mark.parametrize("scenario", ["sync_bus_ready", "async_bus_ready"])
def test_default_mock_for_sync_and_async_routes(monkeypatch, scenario):
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    monkeypatch.delenv("BUS_CROWD_PROVIDER", raising=False)
    def unexpected():
        pytest.fail("모의 혼잡은 외부 공급원을 사용하지 않아야 합니다.")
    monkeypatch.setattr(bus_crowding, "get_client", unexpected)
    with TestClient(app) as client:
        submitted = client.post(RETURN, json={**BODY, "request_id": scenario}, headers={"X-Mock-Scenario": scenario})
        body = submitted.json()
        url = f"{RETURN}/{body['route_request_id']}"
        if scenario == "async_bus_ready":
            assert submitted.status_code == 202
            headers = {TOKEN: body["route_access_token"]}
            assert client.get(url, headers=headers, params={"candidate_id": "c1"}).json()["route_status"] == "processing"
            body = client.get(url, headers=headers).json()
        else:
            assert submitted.status_code == 200
            headers = {TOKEN: submitted.headers[TOKEN]}
        assert evidence(body)["status"] == "unverified"
        assert "boarding_info" not in body["route_candidates"][0]["mode_evidence"]
        selected = client.get(url, headers=headers, params={"candidate_id": "c1"}).json()
        assert evidence(selected)["status"] == "available"
        assert evidence(selected)["is_mock"] is True
        assert boarding(selected) == {"status": "available", "is_mock": True, "legs": [{
            "leg_index": 1, "mode": "bus", "status": "available", "source": "mock",
            "arrivals": [{"arrival_order": 1, "bus_type": "low_floor", "is_last": False}],
            "last_service": {"status": "available", "source": "mock", "departures": [
                {"departs_at": "23:10", "next_day": False, "destination": None},
            ]},
        }]}


def test_kakao_is_unsupported_even_in_real_mode(monkeypatch):
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    with TestClient(app) as client:
        submitted = client.post(
            RETURN, json={**BODY, "request_id": "test-kakao"}, headers={"X-Mock-Scenario": "sync_secondary"},
        )
    assert submitted.status_code == 200 and TOKEN not in submitted.headers
    assert submitted.json()["provider"] == "kakao"
    assert evidence(submitted.json())["status"] == "unsupported"


def test_out_of_seoul_does_not_contact_supplier(routes, monkeypatch):
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    monkeypatch.setattr(routes.tmap, "query", BusRouteProvider("tmap", routes.clock, lat=35.1).query)
    def unexpected():
        pytest.fail("서울 밖의 정류장을 외부에서 조회했습니다.")
    monkeypatch.setattr(bus_crowding, "get_client", unexpected)
    ready = routes.client.post(RETURN, json=BODY)
    selected = routes.client.get(
        f"{RETURN}/{ready.json()['route_request_id']}", headers={TOKEN: ready.headers[TOKEN]},
        params={"candidate_id": "c1"},
    ).json()
    assert evidence(selected)["status"] == "unsupported"
    assert boarding(selected) == {"status": "unsupported", "is_mock": False, "legs": [{
        "leg_index": 1, "mode": "bus", "status": "unsupported", "source": _UPSTREAM, "arrivals": [],
        "last_service": {**_UNKNOWN_LAST_BUS, "status": "unsupported"},
    }]}


def _subway_leg(line, board="서울역", following="시청"):
    return {"mode": "subway", "line": line, "stops": [{"name": board}, {"name": following}]}


def _subway_row(line, direction, order, last):
    return {
        "statnNm": "서울", "subwayId": line, "updnLine": "상행", "trainLineNm": direction,
        "ordkey": f"0{order}001도착0", "barvlDt": "0", "arvlMsg2": "출발", "lstcarAt": last,
        "recptnDt": "2026-12-15 22:00:00",
    }


def _transit_source(monkeypatch, tmp_path, respond):
    monkeypatch.setenv("TRANSIT_PROVIDER", "real")
    monkeypatch.setenv("SEOUL_SUBWAY_API_KEY", "synthetic-subway-key")
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))
    now = lambda: datetime(2026, 12, 15, 22, 0, 5, tzinfo=KST)
    service = real_festival_info.FestivalInfoService(FestivalSource(
        transport=httpx2.MockTransport(respond), now=now,
    ))
    monkeypatch.setattr(real_festival_info, "get_service", lambda: service)
    last_train_client = subway_last_train.SubwayLastTrain(now=now)
    monkeypatch.setattr(subway_last_train, "get_client", lambda: last_train_client)


@pytest.mark.parametrize("festival_first", [False, True], ids=["route-first", "festival-first"])
def test_selected_subway_uses_direction_and_line_and_shares_a26_cache(
    routes, monkeypatch, tmp_path, source, festival_first,
):
    bus_calls, _ = source("success")
    subway_calls = []
    rows = [
        _subway_row("1001", "동묘앞행 - 시청방면", 3, "0"),
        _subway_row("1002", "다른 노선행 - 시청방면", 1, "1"),
        _subway_row("1001", "반대 방향행 - 용산방면", 1, "1"),
        _subway_row("1001", "다른 역행 - 서시청방면", 1, "1"),
        _subway_row("1001", "동묘앞행 - 시청 방면", 2, "1"),
        _subway_row("1004", "진접행 - 회현방면", 1, "9"),
        _subway_row(1001, "동묘앞행 - 시청방면", 1, 0),
    ]

    def respond(request):
        name = request.url.path.rsplit("/", 1)[-1]
        subway_calls.append(name)
        assert name in ("서울", "시청")
        return httpx2.Response(200, json={
            "errorMessage": {"code": "INFO-000", "status": 200}, "realtimeArrivalList": rows if name == "서울" else [],
        })

    def query(route_query):
        provider = BusRouteProvider("tmap", routes.clock)
        result = provider.query(route_query)
        result.candidates[0]["legs"].extend([
            _subway_leg("수도권 1호선(급행)"), _subway_leg("4호선", board="서울", following="회현역"),
            _subway_leg("수도권2호선", board="시청역", following="을지로입구"),
            _subway_leg("인천1호선", board="부평"),
        ])
        result.candidates[1]["legs"].append(_subway_leg("9호선", board="당산", following="여의도"))
        return result

    _transit_source(monkeypatch, tmp_path, respond)
    monkeypatch.setattr(routes.tmap, "query", query)
    station = festival_info.FacilityStation("subway", "sta_1", "서울역", 37.5758, 126.9768, "SEOUL", "subway", "1", None)
    monkeypatch.setattr(festival_info, "nearby_facilities", AsyncMock(return_value=[station]))

    ready = routes.client.post(RETURN, json=BODY)
    assert ready.status_code == 200 and subway_calls == bus_calls == []
    url = f"{RETURN}/{ready.json()['route_request_id']}"
    headers = {TOKEN: ready.headers[TOKEN]}
    assert routes.client.get(url, headers=headers).status_code == 200
    assert subway_calls == bus_calls == []

    a26_url = "/api/v1/festivals/fst_000001/transit"
    a26_params = {"mode": "subway", "radius_m": 1000}
    if festival_first:
        a26 = routes.client.get(a26_url, params=a26_params)
        assert a26.status_code == 200
        assert a26.json()["stations"][0]["arrivals"][0]["line"] == "1호선"
        assert subway_calls == ["서울"] and bus_calls == []

    selected = routes.client.get(url, headers=headers, params={"candidate_id": "c1"})
    assert selected.status_code == 200
    body = selected.json()
    assert "boarding_info" not in body["route_candidates"][1]["mode_evidence"]
    result = boarding(body)
    assert result["status"] == "available" and result["is_mock"] is False
    assert all("heading" not in arrival for leg in result["legs"] for arrival in leg["arrivals"])
    assert [leg["leg_index"] for leg in result["legs"]] == [1, 2, 3, 4, 5]
    assert [leg["status"] for leg in result["legs"]] == ["available", "available", "available", "unknown", "unknown"]
    assert result["legs"][1] == {
        "leg_index": 2, "mode": "subway", "status": "available", "source": "seoul_subway_realtime",
        "arrivals": [{"arrival_order": 1, "is_last": False}, {"arrival_order": 2, "is_last": True}],
        "last_service": {"status": "unknown", "source": subway_last_train.SOURCE, "day_type": "weekday", "departures": []},
    }
    assert result["legs"][2]["arrivals"] == [{"arrival_order": 1, "is_last": None}]
    assert sorted(subway_calls) == ["서울", "시청"]
    assert bus_calls == ["getStationByPos", "getStationByUid", "getArrInfoByRouteAll"]

    a26 = routes.client.get(a26_url, params=a26_params)
    assert a26.status_code == 200 and a26.json()["stations"][0]["arrivals"][0]["is_last"] is False
    assert a26.json()["stations"][0]["arrivals"][0]["heading"] == "동묘앞행 - 시청방면"
    assert boarding(routes.client.get(url, headers=headers, params={"candidate_id": "c1"}).json()) == result
    assert sorted(subway_calls) == ["서울", "시청"] and len(bus_calls) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("case", "expected_calls"), [
    ("missing_key", 0), ("failure", 1), ("timeout", 1), ("malformed_station", 1),
])
async def test_subway_lookup_failure_leaves_selected_route_ready(monkeypatch, tmp_path, case, expected_calls):
    calls = []

    async def respond(request):
        calls.append(request.url.path.rsplit("/", 1)[-1])
        if case == "timeout":
            await asyncio.sleep(0.05)
        if case == "malformed_station":
            return httpx2.Response(200, json={
                "errorMessage": {"code": "INFO-000", "status": 200}, "realtimeArrivalList": [{"statnNm": 123}],
            })
        return httpx2.Response(503)

    _transit_source(monkeypatch, tmp_path, respond)
    if case == "missing_key":
        monkeypatch.delenv("SEOUL_SUBWAY_API_KEY")
        monkeypatch.setattr(real_festival_info, "get_service", lambda: pytest.fail("키 없이 실시간 조회를 시도했어요."))
    if case == "timeout":
        monkeypatch.setattr(bus_crowding, "_SUBWAY_TIMEOUT_S", 0.02)
    candidate = {"candidate_id": "c1", "legs": [_subway_leg("1호선"), _subway_leg("4호선", board="서울", following="회현")]}
    body = {"route_status": "ready", "provider": "tmap", "route_candidates": [candidate]}
    result = await bus_crowding.selected_candidate(body, "c1", None)
    assert result["route_status"] == "ready" and evidence(result)["status"] == "unsupported"
    assert boarding(result)["status"] == "unknown"
    assert boarding(result)["is_mock"] is False
    assert [leg["status"] for leg in boarding(result)["legs"]] == ["unknown", "unknown"]
    assert len(calls) == expected_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(("provider", "mode", "legs", "expected"), [
    ("kakao", "real", [{"mode": "bus"}], "unsupported"),
    ("tmap", "real", [{"mode": "walk"}], "unsupported"),
    ("tmap", "mock", [_subway_leg("4호선")], "available"),
    ("tmap", "", [_subway_leg("4호선")], "available"),
    ("tmap", None, [_subway_leg("4호선")], "available"),
    ("tmap", "other", [_subway_leg("4호선")], "available"),
])
async def test_boarding_lookup_is_skipped_when_unsupported_or_mock(monkeypatch, provider, mode, legs, expected):
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    if mode is None:
        monkeypatch.delenv("TRANSIT_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("TRANSIT_PROVIDER", mode)
    monkeypatch.setenv("SEOUL_SUBWAY_API_KEY", "synthetic-subway-key")
    monkeypatch.setattr(bus_crowding, "get_client", lambda: pytest.fail("외부 조회를 시도했어요."))
    monkeypatch.setattr(real_festival_info, "get_service", lambda: pytest.fail("외부 조회를 시도했어요."))
    body = {"route_status": "ready", "provider": provider, "route_candidates": [{"candidate_id": "c1", "legs": legs}]}
    result = boarding(await bus_crowding.selected_candidate(body, "c1", None))
    assert result["status"] == expected
    assert result["is_mock"] is (expected == "available")
    if provider == "kakao":
        assert result["legs"][0]["last_service"] == {**_UNKNOWN_LAST_BUS, "status": "unsupported"}
    if expected == "available":
        assert result["legs"] == [{
            "leg_index": 0, "mode": "subway", "status": "available", "source": "mock",
            "arrivals": [{"arrival_order": 1, "is_last": False}],
            "last_service": {"status": "available", "source": "mock", "day_type": "weekday", "departures": [
                {"departs_at": "00:12", "next_day": True, "destination": "(모의) 종착역"},
            ]},
        }]
