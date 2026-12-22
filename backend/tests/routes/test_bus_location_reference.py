"""서울 버스 위치 응답의 비식별 고정 XML로 조회·연결 계약을 검증한다."""

import asyncio
from datetime import datetime
from urllib.parse import quote
from xml.etree import ElementTree

import httpx2
import pytest

from api.providers.bus_crowding import BusCrowdingReading, _position_rows, fresh_vehicles, read_bus_positions
from api.providers.festival_source import FestivalSource, FestivalSourceError
from api.providers.route_base import KST
from api.services import bus_crowding

ROUTE_ID = "100100118"
NOW = datetime(2026, 12, 11, 16, 7, 15, tzinfo=KST)


def _xml(*, code="3", time="2026-12-11 16:07:00.0", vehicle="987654321"):
    return (f"<ServiceResult><msgHeader><headerCd>0</headerCd></msgHeader><msgBody><itemList>"
            f"<vehId>{vehicle}</vehId><sectOrd>14</sectOrd><nextStId>111000079</nextStId>"
            f"<gpsX>126.91</gpsX><gpsY>37.59</gpsY><dataTm>{time}</dataTm>"
            f"<congetion>{code}</congetion></itemList></msgBody></ServiceResult>")


@pytest.mark.parametrize(("code", "expected"), [
    ("0", None), ("3", "여유"), ("4", "보통"), ("5", "혼잡"), ("6", "매우혼잡"), ("9", None),
])
def test_official_vehicle_codes_do_not_infer_missing(code, expected):
    snapshot = _position_rows(ElementTree.fromstring(_xml(code=code)), ROUTE_ID, NOW)
    assert snapshot.vehicles[0].crowding == expected


def test_location_key_single_encoding_and_route_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", quote("synthetic/key+value", safe=""))
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))
    calls = []
    clock = [0.0]

    async def respond(request):
        calls.append(str(request.url))
        assert request.url.params["serviceKey"] == "synthetic/key+value"
        assert request.url.params["busRouteId"] == ROUTE_ID
        return httpx2.Response(200, text=_xml())

    client = FestivalSource(transport=httpx2.MockTransport(respond), now=lambda: NOW, clock=lambda: clock[0])

    async def check():
        first, second = await asyncio.gather(read_bus_positions(client, ROUTE_ID), read_bus_positions(client, ROUTE_ID))
        assert first is second and len(calls) == 1
        assert first.vehicles[0].crowding == "여유"
        assert len(fresh_vehicles(first, NOW)) == 1
        clock[0] = 59
        assert await read_bus_positions(client, ROUTE_ID) is first
        assert len(calls) == 1
        clock[0] = 60
        await read_bus_positions(client, ROUTE_ID)
        assert len(calls) == 2

    asyncio.run(check())


def test_missing_and_stale_are_not_uncrowded(monkeypatch, tmp_path):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic")
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))

    async def respond(request):
        return httpx2.Response(200, text=_xml(code="0", time="2026-12-11 15:00:00"))

    client = FestivalSource(transport=httpx2.MockTransport(respond), now=lambda: NOW)
    snapshot = asyncio.run(read_bus_positions(client, ROUTE_ID))
    assert snapshot.vehicles[0].crowding is None
    assert fresh_vehicles(snapshot, NOW) == ()


def test_direct_vehicle_match_and_distribution_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic")
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))

    async def respond(request):
        return httpx2.Response(200, text=_xml())

    client = FestivalSource(transport=httpx2.MockTransport(respond), now=lambda: NOW)
    monkeypatch.setattr(bus_crowding, "get_client", lambda: client)
    matched = BusCrowdingReading((None, None), NOW, ROUTE_ID, 20, ("987654321", None))
    result = asyncio.run(bus_crowding._vehicle_reference(ROUTE_ID, matched))
    assert result["status"] == "vehicle_matched"
    assert result["matched_arrivals"][0]["crowding"] == "여유"
    unmatched = BusCrowdingReading((None, None), NOW, ROUTE_ID, 20, ("other", None))
    result = asyncio.run(bus_crowding._vehicle_reference(ROUTE_ID, unmatched))
    assert result["status"] == "distribution"
    assert result["distribution"] == {"여유": 1}
    assert "matched_arrivals" not in result


def test_timeout_keeps_arrival_reference(monkeypatch):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic")

    async def broken(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(bus_crowding, "read_bus_positions", broken)
    result = asyncio.run(bus_crowding._vehicle_reference(ROUTE_ID))
    assert result == {"status": "timeout"}


def test_wrapped_source_timeout_is_distinct(monkeypatch):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic")

    async def broken(*args, **kwargs):
        raise FestivalSourceError("synthetic timeout", timed_out=True)

    monkeypatch.setattr(bus_crowding, "read_bus_positions", broken)
    assert asyncio.run(bus_crowding._vehicle_reference(ROUTE_ID)) == {"status": "timeout"}


def test_source_failure_keeps_route_and_does_not_infer_crowding(monkeypatch):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic")

    async def broken(*args, **kwargs):
        raise FestivalSourceError("synthetic failure")

    monkeypatch.setattr(bus_crowding, "read_bus_positions", broken)
    result = asyncio.run(bus_crowding._vehicle_reference(ROUTE_ID))
    assert result == {"status": "failed"}


def test_location_http_failure_has_no_automatic_retry(monkeypatch, tmp_path):
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic")
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))
    calls = []

    async def respond(request):
        calls.append(request.url.path)
        return httpx2.Response(503)

    client = FestivalSource(transport=httpx2.MockTransport(respond), now=lambda: NOW)
    monkeypatch.setattr(bus_crowding, "get_client", lambda: client)
    assert asyncio.run(bus_crowding._vehicle_reference(ROUTE_ID)) == {"status": "failed"}
    assert len(calls) == 1
