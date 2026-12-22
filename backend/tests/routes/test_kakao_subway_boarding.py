"""A05 카카오 지하철 승차와 막차 정보를 고정 입력으로 검증한다."""

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api.providers import subway_last_train, transit_arrivals
from api.providers.bus_crowding import BusArrival, BusCrowdingReading
from api.providers.route_base import KST, ProviderResult
from api.schemas.festival_info import TransitArrival
from api.services import bus_crowding, metro_station_access
from api.services.real_routes import RealRouteService, _RouteRecord

_NOW = datetime(2026, 12, 22, 21, tzinfo=KST)
_DAY = _NOW.date()
_TRAIN_DEPARTURE = transit_arrivals.LastDeparture("00:22", True, "성수")


def _subway(line="수도권 2호선", board="강남역(부역명)", following="역삼역", **coordinates):
    return {
        "mode": "subway", "line": line,
        "stops": [{"name": board, **coordinates}, {"name": following}],
    }


def _body(*legs, provider="kakao"):
    return {
        "route_status": "ready", "provider": provider,
        "route_candidates": [{"candidate_id": "c1", "legs": list(legs)}],
    }


async def _evidence(body, secondary_identities=None):
    result = await bus_crowding.selected_candidate(body, "c1", None, secondary_identities)
    return result["route_candidates"][0]["mode_evidence"]


def _train(order, is_last, *, line="1002", next_station="역삼", direction="내선"):
    return transit_arrivals.SubwayTrain(
        TransitArrival(line=line, is_last=is_last, direction=direction), next_station, order,
    )


@pytest.fixture
def suppliers(monkeypatch):
    monkeypatch.setenv("TRANSIT_PROVIDER", "real")
    monkeypatch.setenv("SEOUL_SUBWAY_API_KEY", "synthetic-realtime-key")
    trains = AsyncMock(return_value=[
        _train(3, False), _train(1, True, line="1007"), _train(1, False, next_station="교대"),
        _train(2, True), _train(1, False),
    ])
    departures = AsyncMock(return_value=(_TRAIN_DEPARTURE,))
    monkeypatch.setattr(bus_crowding, "_subway_trains", trains)
    monkeypatch.setattr(
        subway_last_train, "get_client", lambda: SimpleNamespace(now=lambda: _NOW, departures=departures),
    )
    return trains, departures


@pytest.mark.asyncio
async def test_kakao_name_only_boarding_returns_mock_arrival_and_timetable(monkeypatch, suppliers):
    monkeypatch.setenv("TRANSIT_PROVIDER", "mock")
    body = _body(_subway(line="수도권 2호선(내선)"))
    original = deepcopy(body)
    result = await bus_crowding.selected_candidate(body, "c1", None)
    selected = result["route_candidates"][0]
    assert selected["mode_evidence"]["boarding_info"] == {
        "status": "available", "is_mock": True,
        "legs": [{
            "leg_index": 0, "mode": "subway", "status": "available", "source": "mock",
            "arrivals": [{"arrival_order": 1, "is_last": False}],
            "last_service": {
                "status": "available", "source": "mock", "day_type": "weekday",
                "departures": [{"departs_at": "00:12", "next_day": True, "destination": "(모의) 종착역"}],
            },
        }],
    }
    assert body == original
    assert selected["legs"] == original["route_candidates"][0]["legs"]
    for supplier in suppliers:
        supplier.assert_not_awaited()


@pytest.mark.asyncio
async def test_kakao_name_only_boarding_and_last_train_match_tmap(suppliers):
    kakao = (await _evidence(_body(_subway())))["boarding_info"]
    trains, departures = suppliers
    trains.assert_awaited_once_with("강남")
    departures.assert_awaited_once_with("강남", "수도권 2호선", "내선", _DAY)
    assert kakao == {
        "status": "available", "is_mock": False,
        "legs": [{
            "leg_index": 0, "mode": "subway", "status": "available", "source": "seoul_subway_realtime",
            "arrivals": [{"arrival_order": 1, "is_last": False}, {"arrival_order": 2, "is_last": True}],
            "last_service": {
                "status": "available", "source": subway_last_train.SOURCE, "day_type": "weekday",
                "departures": [{"departs_at": "00:22", "next_day": True, "destination": "성수"}],
            },
        }],
    }
    tmap = (await _evidence(_body(_subway(lat=37.49, lng=127.03), provider="tmap")))["boarding_info"]
    assert kakao == tmap


@pytest.mark.asyncio
async def test_kakao_secondary_selection_uses_its_compact_subway_leg(suppliers):
    record = _RouteRecord(
        route_id="test-route", access_token="test-token", direction="return",
        request=None, request_key="test-key", festival_id="fst_000001", body_hash="test-hash",
        depart_at=_NOW, updated_at=_NOW, sync_deadline=0, deadline=0,
    )
    service = RealRouteService(
        now=lambda: _NOW, controls=SimpleNamespace(snapshot=lambda _: record.control),
    )
    leg = _subway(lat=37.49, lng=127.03)
    leg["path"] = [[37.49, 127.03], [37.50, 127.04]]
    original = _body(leg)
    result = ProviderResult("kakao", "secondary", _NOW.isoformat(), original["route_candidates"], [])
    service._remember_secondary(record, result)
    body, identities, _ = await service.secondary_selection(record.route_id, record.access_token, "c1")
    compact_legs = body["route_candidates"][0]["legs"]
    assert compact_legs == [_subway()]
    live_candidates = service.live_candidates_for_selection(record.route_id)
    assert live_candidates is None

    selected = await bus_crowding.selected_candidate(body, "c1", live_candidates, identities)
    selected_candidate = selected["route_candidates"][0]
    assert selected_candidate["legs"] == compact_legs == [_subway()]
    boarding = selected_candidate["mode_evidence"]["boarding_info"]
    assert boarding["legs"][0]["status"] == boarding["legs"][0]["last_service"]["status"] == "available"
    trains, departures = suppliers
    trains.assert_awaited_once_with("강남")
    departures.assert_awaited_once_with("강남", "수도권 2호선", "내선", _DAY)


@pytest.mark.asyncio
@pytest.mark.parametrize(("line", "board", "following"), [
    pytest.param("9호선", "봉은사역", "삼성중앙", id="bongeunsa-extension"),
    pytest.param("9호선", "종합운동장", "봉은사", id="sports-complex-extension"),
    pytest.param("수인분당선", "선릉", "한티", id="seolleung-bundang"),
    pytest.param("1호선", "신도림", "구로", id="sindorim-gyeongbu"),
    pytest.param("1호선", "구로", "가산디지털단지", id="guro-gyeongbu"),
    pytest.param("5호선", "양평", "영등포구청", id="yangpyeong-seoul"),
])
async def test_kakao_catalog_station_returns_mock_boarding(monkeypatch, suppliers, line, board, following):
    monkeypatch.setenv("TRANSIT_PROVIDER", "mock")
    boarding = (await _evidence(_body(_subway(line, board, following))))["boarding_info"]
    assert boarding["status"] == "available"
    assert boarding["legs"][0]["status"] == "available"
    assert boarding["legs"][0]["last_service"]["status"] == "available"
    for supplier in suppliers:
        supplier.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("line", ["미확인", ""], ids=["unknown-line", "missing-line"])
@pytest.mark.parametrize(("mode", "status"), [("real", "unknown"), ("mock", "available")])
async def test_kakao_inside_station_with_unknown_line(monkeypatch, suppliers, line, mode, status):
    # 역 이름만으로 서울 범위를 판단하면 모의 승차 정보도 제공한다.
    # 실시간 승차·막차 조회는 여전히 노선 정보가 필요하다.
    monkeypatch.setenv("TRANSIT_PROVIDER", mode)
    boarding = (await _evidence(_body(_subway(line=line))))["boarding_info"]
    assert boarding["status"] == status
    assert boarding["legs"][0]["status"] == status
    assert boarding["legs"][0]["last_service"]["status"] == status
    for supplier in suppliers:
        supplier.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("leg", "status"), [
    pytest.param(_subway(line="2호선", board="서면", following="부암"), "unknown", id="station-not-in-catalog"),
    pytest.param(_subway(board=None), "unknown", id="missing-station-name"),
    pytest.param(_subway(line="경강선", board="판교역", following="이매"), "unsupported", id="outside-seoul"),
    pytest.param(_subway("인천1호선", "인천터미널", "문학경기장"), "unsupported", id="incheon-terminal"),
    pytest.param(_subway("수인분당선", "원인재", "연수"), "unsupported", id="all-woninjae-matches-outside-seoul"),
    pytest.param(_subway("중앙선", "양평", "원덕"), "unsupported", id="yangpyeong-catalog-line"),
    pytest.param(_subway("경의중앙선", "양평", "원덕"), "unknown", id="yangpyeong-unmatched-catalog-line"),
    pytest.param(_subway(lat=35.1, lng=129.0), "unsupported", id="supplied-outside-coordinates"),
])
@pytest.mark.parametrize("mode", ["real", "mock"])
async def test_kakao_unavailable_station_skips_both_suppliers(monkeypatch, suppliers, leg, status, mode):
    monkeypatch.setenv("TRANSIT_PROVIDER", mode)
    boarding = (await _evidence(_body(leg)))["boarding_info"]
    assert boarding["status"] == status
    assert boarding["legs"][0]["status"] == status
    assert boarding["legs"][0]["arrivals"] == []
    assert boarding["legs"][0]["last_service"] == {
        "status": status, "source": subway_last_train.SOURCE, "day_type": "weekday", "departures": [],
    }
    for supplier in suppliers:
        supplier.assert_not_awaited()


@pytest.mark.asyncio
async def test_kakao_duplicate_normalized_name_and_line_inside_seoul(monkeypatch, suppliers):
    stations = (
        {"station_id": "first", "name": "강남", "line": "2호선", "lat": 37.49, "lng": 127.03},
        {"station_id": "second", "name": "강남역（부역명）", "line": "서울 ２호선", "lat": 37.50, "lng": 127.04},
    )
    monkeypatch.setattr(metro_station_access, "load_stations", lambda: stations)
    boarding = (await _evidence(_body(_subway())))["boarding_info"]
    # 같은 이름과 노선의 행이 여러 개여도 모두 서울 안이면 승차역을 확인할 수 있다.
    assert boarding["status"] == "available"
    assert boarding["legs"][0]["last_service"]["status"] == "available"
    trains, departures = suppliers
    trains.assert_awaited_once_with("강남")
    departures.assert_awaited_once_with("강남", "수도권 2호선", "내선", _DAY)


@pytest.mark.asyncio
@pytest.mark.parametrize(("line", "outside_line", "status"), [
    pytest.param("경의중앙선", "경의중앙선", "unsupported", id="matching-outside-line"),
    pytest.param("9호선", "경의중앙선", "unknown", id="no-matching-line"),
    pytest.param("5호선", "서울 ５호선", "unknown", id="matching-line-still-mixed"),
])
async def test_kakao_catalog_mixed_coverage_uses_matching_line(monkeypatch, suppliers, line, outside_line, status):
    # 실제 목록의 서울 밖 양평은 중앙선으로 표기되어 있어 경의중앙선 일치 사례를 고정값으로 검증한다.
    stations = (
        {"name": "양평", "line": "5호선", "lat": 37.52, "lng": 126.89},
        {"name": "양평역(부역명)", "line": outside_line, "lat": 37.49, "lng": 127.49},
    )
    monkeypatch.setattr(metro_station_access, "load_stations", lambda: stations)
    boarding = (await _evidence(_body(_subway(line, "양평", "원덕"))))["boarding_info"]
    assert boarding["status"] == status
    assert boarding["legs"][0]["status"] == status
    assert boarding["legs"][0]["arrivals"] == []
    last_service = boarding["legs"][0]["last_service"]
    assert last_service["status"] == status
    assert last_service["departures"] == []
    for supplier in suppliers:
        supplier.assert_not_awaited()


@pytest.mark.asyncio
async def test_valid_supplied_coordinates_skip_station_catalog(monkeypatch, suppliers):
    def unexpected_catalog():
        pytest.fail("유효한 공급자 좌표가 있는데 역 목록을 조회했어요.")

    monkeypatch.setattr(metro_station_access, "load_stations", unexpected_catalog)
    boarding = (await _evidence(_body(_subway(lat=37.49, lng=127.03))))["boarding_info"]
    assert boarding["status"] == "available"
    trains, departures = suppliers
    trains.assert_awaited_once_with("강남")
    departures.assert_awaited_once_with("강남", "수도권 2호선", "내선", _DAY)


@pytest.mark.asyncio
@pytest.mark.parametrize("latitude", [None, float("nan"), True, 91])
async def test_invalid_supplied_coordinates_fall_back_to_catalog(suppliers, latitude):
    boarding = (await _evidence(_body(_subway(lat=latitude, lng=127.03))))["boarding_info"]
    assert boarding["status"] == "available"
    suppliers[0].assert_awaited_once_with("강남")


@pytest.mark.asyncio
async def test_subway_does_not_change_verified_kakao_bus_evidence(monkeypatch, suppliers):
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    monkeypatch.delenv("SEOUL_BUS_LOCATION_API_KEY", raising=False)
    client = object()
    monkeypatch.setattr(bus_crowding, "get_client", lambda: client)
    read = AsyncMock(return_value=BusCrowdingReading(
        ("보통", None), _NOW, arrivals=(BusArrival("보통", "low_floor", False),),
        last_departure=transit_arrivals.LastDeparture("23:40", False, None),
    ))
    monkeypatch.setattr(bus_crowding, "read_verified_arrivals", read)
    bus_leg = {"mode": "bus", "line": "3412"}
    identities = {"c1": [{
        "leg_index": 0, "status": "identified", "basis": "bis", "route_id": "r1",
        "board_stop_id": "s1", "next_stop_id": "s2", "alight_stop_id": "s3",
    }]}

    bus_only = await _evidence(_body(bus_leg), identities)
    mixed = await _evidence(_body(bus_leg, _subway()), identities)
    assert mixed["bus_crowding"] == bus_only["bus_crowding"]
    bus, subway = mixed["boarding_info"]["legs"]
    assert bus == bus_only["boarding_info"]["legs"][0]
    assert bus["source"] == "seoul_bus_bis_verified"
    assert bus["arrivals"] == [{"arrival_order": 1, "bus_type": "low_floor", "is_last": False}]
    assert bus["last_service"]["departures"] == [{"departs_at": "23:40", "next_day": False, "destination": None}]
    assert subway["leg_index"] == 1 and subway["status"] == "available"
    assert read.await_count == 2
    read.assert_awaited_with(client, "r1", "s1", "s2", "s3")
