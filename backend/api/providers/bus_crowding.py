"""서울 버스 승차 정류장의 노선·방향 대조와 차내 혼잡 조회."""

import asyncio
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from math import isfinite
from typing import Any
from xml.etree import ElementTree

from api.providers.festival_source import FestivalSource
from api.providers.route_base import KST, as_kst
from api.providers.transit_arrivals import (
    BusType, LastDeparture, distance_m, last_service_flag, seoul_bus_crowding, seoul_bus_type, seoul_items, service_day,
)
from api.services.api_call_status import record_result

MATCH_DISTANCE_M = 30
CACHE_TTL_S = 60
LOOKUP_TIMEOUT_S = 3
_BASE = "http://ws.bus.go.kr/api/rest/"
_NEARBY = _BASE + "stationinfo/getStationByPos"
_STATION = _BASE + "stationinfo/getStationByUid"
_ROUTE = _BASE + "arrive/getArrInfoByRouteAll"
_POSITION = _BASE + "buspos/getBusPosByRtid"
LOCATION_MAX_AGE_S = 120  # 표시용 보수적 기준. 공식 측정 주기를 뜻하지 않는다.
_POSITION_CODES = {"3": "여유", "4": "보통", "5": "혼잡", "6": "매우혼잡"}
_LINE_PREFIX = re.compile(r"^(?:간선|지선|광역|순환|마을|심야|공항|일반|급행|좌석|직행좌석|버스)\s*:\s*")


def stop_name(value: Any) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", _text(value)).casefold() if char.isalnum())


def route_number(value: Any) -> str:
    line = _LINE_PREFIX.sub("", unicodedata.normalize("NFKC", _text(value)))
    return "".join(line.casefold().split()).removesuffix("번")


@dataclass(frozen=True)
class BoardingStop:
    name: str
    lat: float
    lng: float
    line: str
    next_stop: str


@dataclass(frozen=True)
class SeoulStation:
    ars_id: str
    node_id: str


@dataclass(frozen=True)
class BusArrival:
    crowding: str | None
    bus_type: BusType | None
    is_last: bool | None


@dataclass(frozen=True)
class BusBoarding:
    arrivals: tuple[BusArrival, ...] = ()
    last_departure: LastDeparture | None = None
    route_id: str | None = None
    board_order: int | None = None
    vehicle_ids: tuple[str | None, ...] = ()
    fetched_at: datetime | None = None


@dataclass(frozen=True)
class BusCrowdingReading:
    levels: tuple[str | None, ...]
    fetched_at: datetime
    route_id: str | None = None
    board_order: int | None = None
    vehicle_ids: tuple[str | None, ...] = ()
    arrivals: tuple[BusArrival, ...] = ()
    last_departure: LastDeparture | None = None


@dataclass(frozen=True)
class BusVehicle:
    vehicle_id: str
    route_id: str
    section_order: int
    next_stop_id: str | None
    lat: float
    lng: float
    observed_at: datetime
    crowding: str | None


@dataclass(frozen=True)
class BusPositionSnapshot:
    route_id: str
    vehicles: tuple[BusVehicle, ...]
    fetched_at: datetime


def _source_time(value: str) -> datetime:
    raw = value.strip().removesuffix(".0")
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S"):
        try:
            return datetime.strptime(raw, pattern).replace(tzinfo=KST)
        except ValueError:
            pass
    raise ValueError("차량 원천 시각 형식 오류")


def _position_rows(root: ElementTree.Element, route_id: str, fetched_at: datetime) -> BusPositionSnapshot:
    if root.tag != "ServiceResult":
        raise ValueError("차량 응답 형식 오류")
    code = root.findtext(".//headerCd")
    if code not in (None, "0"):
        raise ValueError("차량 응답 실패")
    vehicles = []
    for row in root.findall(".//itemList"):
        vehicle_id = (row.findtext("vehId") or "").strip()
        try:
            order = int(row.findtext("sectOrd") or "")
            lat, lng = float(row.findtext("gpsY") or ""), float(row.findtext("gpsX") or "")
            observed_at = _source_time(row.findtext("dataTm") or "")
        except (ValueError, OverflowError):
            continue
        if not vehicle_id or order < 1 or not (isfinite(lat) and isfinite(lng)) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            continue
        vehicles.append(BusVehicle(
            vehicle_id, route_id, order, (row.findtext("nextStId") or "").strip() or None,
            lat, lng, observed_at, _POSITION_CODES.get((row.findtext("congetion") or "").strip()),
        ))
    if len({vehicle.vehicle_id for vehicle in vehicles}) != len(vehicles):
        raise ValueError("차량 ID 중복")
    return BusPositionSnapshot(route_id, tuple(vehicles), fetched_at)


async def read_bus_positions(client: FestivalSource, route_id: str) -> BusPositionSnapshot:
    if not re.fullmatch(r"[0-9]{9}", route_id):
        raise ValueError("노선 ID 형식 오류")

    async def load() -> BusPositionSnapshot:
        async with asyncio.timeout(LOOKUP_TIMEOUT_S):
            return await client.request(
                "seoul_bus_location", _POSITION, parse_xml=lambda root: _position_rows(root, route_id, client.now()),
                params={"busRouteId": route_id}, key_env="SEOUL_BUS_LOCATION_API_KEY", retry=False,
            )

    return await client.cached("route_bus_positions", route_id, CACHE_TTL_S, load)


def fresh_vehicles(snapshot: BusPositionSnapshot, now: datetime) -> tuple[BusVehicle, ...]:
    age = as_kst(now)
    return tuple(vehicle for vehicle in snapshot.vehicles
                 if timedelta(0) <= age - vehicle.observed_at <= timedelta(seconds=LOCATION_MAX_AGE_S))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _nearby_stations(rows: list[dict[str, Any]], stop: BoardingStop) -> tuple[SeoulStation, ...]:
    stations = set()
    for row in rows:
        name = row.get("stationNm") or row.get("stNm")
        ars_id = _text(row.get("arsId"))
        node_id = _text(row.get("stationId") or row.get("stId"))
        if stop_name(name) != stop.name or not re.fullmatch(r"[0-9]{5}", ars_id):
            continue
        try:
            lat, lng = float(row["gpsY"]), float(row["gpsX"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if abs(lat) <= 90 and abs(lng) <= 180 and distance_m(stop.lat, stop.lng, lat, lng) <= MATCH_DISTANCE_M:
            stations.add(SeoulStation(ars_id, node_id))
    return tuple(sorted(stations, key=lambda station: (station.ars_id, station.node_id)))


def _station_routes(rows: list[dict[str, Any]], station: SeoulStation, line: str) -> set[str]:
    return {
        route_id for row in rows
        if _text(row.get("arsId")) == station.ars_id
        and route_number(row.get("rtNm")) == line
        and re.fullmatch(r"[0-9]{9}", route_id := _text(row.get("busRouteId")))
    }


def _direction_matches(
    rows: list[dict[str, Any]], route_id: str, stations: set[SeoulStation], stop: BoardingStop,
) -> list[dict[str, Any]]:
    ordered = {}
    for row in rows:
        if _text(row.get("busRouteId")) != route_id or route_number(row.get("rtNm")) != stop.line:
            continue
        order_text = str(row["staOrd"])
        if not re.fullmatch(r"[0-9]+", order_text):
            raise ValueError
        order = int(order_text)
        if order in ordered or order < 1:
            # 동일 순번이 두 번 나오면 진행 방향을 증명할 수 없다.
            raise ValueError
        ordered[order] = row

    matches = []
    for order, row in ordered.items():
        if stop_name(row.get("stNm")) != stop.name:
            continue
        ars_id, node_id = _text(row.get("arsId")), _text(row.get("stId"))
        if not any(station.ars_id == ars_id and station.node_id in ("", node_id) for station in stations):
            continue
        following = ordered.get(order + 1, {})
        # TMAP 승차 정류장 바로 다음 정류장이 서울 노선의 증가하는 순번과 같아야 한다.
        if stop_name(following.get("stNm")) == stop.next_stop:
            matches.append(row)
    return matches


def _last_departure(stamp: str, day: date) -> LastDeparture | None:
    if not re.fullmatch(r"[0-9]{12}(?:[0-9]{2})?", stamp):
        return None
    try:
        day_offset = (date.fromisoformat(stamp[:8]) - day).days
    except ValueError:
        return None
    if day_offset not in (0, 1):
        return None
    hour, minute = int(stamp[8:10]) + 24 * day_offset, int(stamp[10:12])
    if hour >= 48 or minute >= 60 or int(stamp[12:] or "0") >= 60:
        return None
    return LastDeparture.from_service_time(hour, minute, None)


async def read_bus_boarding(client: FestivalSource, stop: BoardingStop) -> BusBoarding:
    async def load() -> tuple[tuple[BusArrival, ...], str, str | None, int | None, tuple[str | None, ...], datetime]:
        nearby = await client.request(
            "seoul_bus_station", _NEARBY,
            lambda body: _nearby_stations(seoul_items(body), stop),
            params={"tmX": stop.lng, "tmY": stop.lat, "radius": MATCH_DISTANCE_M, "resultType": "json"},
        )
        route_ids_by_station = await asyncio.gather(*(
            client.request(
                "seoul_bus_station", _STATION,
                lambda body, station=station: _station_routes(seoul_items(body), station, stop.line),
                params={"arsId": station.ars_id, "resultType": "json"},
            )
            for station in nearby
        ), return_exceptions=True)
        stations_by_route: dict[str, set[SeoulStation]] = {}
        for station, route_ids in zip(nearby, route_ids_by_station, strict=True):
            if isinstance(route_ids, BaseException):
                raise route_ids
            for route_id in route_ids:
                stations_by_route.setdefault(route_id, set()).add(station)

        matches_by_route = await asyncio.gather(*(
            _route_arrival_rows(client, route_id)
            for route_id, stations in stations_by_route.items()
        ), return_exceptions=True)
        matches = []
        for (route_id, stations), rows in zip(stations_by_route.items(), matches_by_route, strict=True):
            if isinstance(rows, BaseException):
                raise rows
            matches.extend(_direction_matches(rows, route_id, stations, stop))
        if len(matches) != 1:
            return (), "", None, None, (), client.now()
        row = matches[0]
        arrivals = tuple(
            BusArrival(
                seoul_bus_crowding(row, order), seoul_bus_type(row, order), last_service_flag(row.get(f"isLast{order}")),
            )
            for order in (1, 2)
        )
        order_text = _text(row.get("staOrd"))
        order = int(order_text) if order_text.isdecimal() else None
        return (arrivals, _text(row.get("lastTm")), _text(row.get("busRouteId")) or None,
                order, tuple(_text(row.get(f"vehId{index}")) or None for index in (1, 2)), client.now())

    key = sha256(repr(stop).encode()).hexdigest()

    async def bounded_load() -> tuple[tuple[BusArrival, ...], str, str | None, int | None, tuple[str | None, ...], datetime]:
        try:
            async with asyncio.timeout(LOOKUP_TIMEOUT_S):
                result = await load()
        except Exception:
            await record_result("bus_crowd", "failed")
            raise
        await record_result("bus_crowd", "success")
        return result

    arrivals, last_time, route_id, order, vehicle_ids, fetched_at = await client.cached(
        "route_bus_crowding", key, CACHE_TTL_S, bounded_load,
    )
    return BusBoarding(arrivals, _last_departure(last_time, service_day(client.now())),
                       route_id, order, vehicle_ids, fetched_at)


async def read_bus_arrivals(client: FestivalSource, stop: BoardingStop) -> tuple[BusArrival, ...]:
    return (await read_bus_boarding(client, stop)).arrivals


async def _route_arrival_rows(client: FestivalSource, route_id: str) -> list[dict[str, Any]]:
    async def load() -> list[dict[str, Any]]:
        return await client.request(
            "seoul_bus_arrival", _ROUTE, lambda body: seoul_items(body),
            params={"busRouteId": route_id, "resultType": "json"}, retry=False,
        )

    return await client.cached("seoul_bus_route_arrival_rows", route_id, CACHE_TTL_S, load)



async def read_crowding(client: FestivalSource, stop: BoardingStop) -> BusCrowdingReading:
    boarding = await read_bus_boarding(client, stop)
    return BusCrowdingReading(tuple(arrival.crowding for arrival in boarding.arrivals),
                              boarding.fetched_at or client.now(), boarding.route_id,
                              boarding.board_order, boarding.vehicle_ids)



async def read_verified_arrivals(
    client: FestivalSource, route_id: str, board_stop_id: str, next_stop_id: str, alight_stop_id: str,
) -> BusCrowdingReading:
    """BIS로 검증한 카카오 탑승 구간에 도착 차량을 연결한다."""
    if not re.fullmatch(r"[0-9]{9}", route_id) or not all(
        re.fullmatch(r"[0-9]+", code) for code in (board_stop_id, next_stop_id, alight_stop_id)
    ):
        raise ValueError("검증된 버스 식별자가 없습니다")

    def parse(rows: list[dict[str, Any]]) -> BusCrowdingReading:
        rows = [row for row in rows if _text(row.get("busRouteId")) == route_id]
        ordered: dict[int, dict[str, Any]] = {}
        for row in rows:
            order_text = str(row.get("staOrd", ""))
            if not order_text.isdecimal() or int(order_text) in ordered:
                raise ValueError("노선 순번 불일치")
            ordered[int(order_text)] = row
        matches = [(order, row) for order, row in ordered.items()
                   if _text(row.get("stId")) == board_stop_id
                   and _text(ordered.get(order + 1, {}).get("stId")) == next_stop_id
                   and any(later > order and _text(value.get("stId")) == alight_stop_id
                           for later, value in ordered.items())]
        if len(matches) != 1:
            return BusCrowdingReading((), client.now())
        order, row = matches[0]
        arrivals = tuple(
            BusArrival(
                seoul_bus_crowding(row, index),
                seoul_bus_type(row, index),
                last_service_flag(row.get(f"isLast{index}")),
            )
            for index in (1, 2)
        )
        last_dep = _last_departure(_text(row.get("lastTm")), service_day(client.now()))
        return BusCrowdingReading(
            tuple(seoul_bus_crowding(row, index) for index in (1, 2)), client.now(), route_id, order,
            tuple(_text(row.get(f"vehId{index}")) or None for index in (1, 2)),
            arrivals, last_dep,
        )

    async def load() -> BusCrowdingReading:
        async with asyncio.timeout(LOOKUP_TIMEOUT_S):
            return parse(await _route_arrival_rows(client, route_id))

    return await client.cached(
        "route_bus_verified_arrivals", f"{route_id}:{board_stop_id}:{next_stop_id}:{alight_stop_id}",
        CACHE_TTL_S, load,
    )
