"""선택한 귀가 후보에 차내 혼잡과 버스·지하철 승차 정보를 붙인다."""

import asyncio
from collections import Counter
import os
import re
from dataclasses import asdict
from functools import lru_cache
from typing import Any
from unicodedata import normalize

from api.errors import ApiError
from api.providers import subway_last_train, transit_arrivals
from api.providers.bus_crowding import (
    BoardingStop, BusBoarding, BusCrowdingReading, fresh_vehicles, read_bus_boarding,
    read_bus_positions, read_crowding, read_verified_arrivals, route_number, stop_name,
)
from api.providers.festival_source import FestivalSource, FestivalSourceError
from api.services import metro_station_access, real_festival_info
from api.services.metro_accessibility import normalize_station_name
from api.services.mock_routes import mock_boarding_arrivals, mock_last_service

_BUS_SOURCE = "seoul_bus_15000314"
_SUBWAY_SOURCE = "seoul_subway_realtime"
_SUBWAY_TIMEOUT_S = 3
_SUBWAY_LINE_IDS = {
    **{f"{n}호선": str(1000 + n) for n in range(1, 10)},
    "중앙선": "1061", "경의중앙선": "1063", "공항철도": "1065", "경춘선": "1067",
    "수인분당선": "1075", "신분당선": "1077", "경강선": "1081", "우이신설선": "1092",
    "서해선": "1093", "gtx-a": "1032",
}


def get_client() -> FestivalSource:
    # The festival map and selected route use one source cache and quota guard per API process.
    return real_festival_info.get_service().source


def _boarding_stop(leg: dict[str, Any]) -> BoardingStop | None:
    stops = leg.get("stops")
    if not isinstance(stops, list) or len(stops) < 2:
        return None
    board, following = stops[:2]
    if not isinstance(board, dict) or not isinstance(following, dict):
        return None
    name = stop_name(board.get("name"))
    next_stop = stop_name(following.get("name"))
    line = route_number(leg.get("line"))
    lat, lng = board.get("lat"), board.get("lng")
    if (
        name and next_stop and name != next_stop and line
        and isinstance(lat, (float, int)) and isinstance(lng, (float, int))
    ):
        return BoardingStop(name, lat, lng, line, next_stop)
    return None


def _status(legs: list[dict[str, Any]]) -> str:
    statuses = {leg["status"] for leg in legs}
    return next((status for status in ("available", "timeout", "failed", "unknown")
                 if status in statuses), "unsupported")


def _outside_seoul(lat: float, lng: float) -> bool:
    return not (37.4 <= lat <= 37.75 and 126.7 <= lng <= 127.3)


def _boarding_outside_seoul(leg: dict[str, Any]) -> bool:
    stops = leg.get("stops")
    if not isinstance(stops, list) or not stops or not isinstance(stops[0], dict):
        return False
    lat, lng = stops[0].get("lat"), stops[0].get("lng")
    return isinstance(lat, (float, int)) and isinstance(lng, (float, int)) and _outside_seoul(lat, lng)


def _last_service(
    source: str, departures: tuple[transit_arrivals.LastDeparture, ...] = (), *,
    unsupported: bool = False, day_type: str | None = None,
) -> dict[str, Any]:
    result = {
        "status": "unsupported" if unsupported else "available" if departures else "unknown",
        "source": source,
        "departures": [asdict(departure) for departure in departures],
    }
    if day_type is not None:
        result["day_type"] = day_type
    return result


def _boarding_leg(
    index: int, mode: str, source: str, status: str, arrivals: list[dict[str, object]] | None = None,
    *, last_service: dict[str, Any],
) -> dict[str, Any]:
    return {
        "leg_index": index, "mode": mode, "status": status, "source": source,
        "arrivals": arrivals or [], "last_service": last_service,
    }


async def _bus_leg(
    index: int, leg: dict[str, Any], crowding_mode: str | None, boarding_mock: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    stop = _boarding_stop(leg)
    source = "mock" if boarding_mock else _BUS_SOURCE
    outside_seoul = _boarding_outside_seoul(leg)
    if stop is not None and outside_seoul:
        return {"leg_index": index, "status": "unsupported"}, _boarding_leg(
            index, "bus", source, "unsupported", last_service=_last_service(source, unsupported=True),
        )

    reading = BusBoarding()
    crowding: dict[str, Any] = {"leg_index": index, "status": "unknown"}
    if stop is not None and crowding_mode is not None:
        if crowding_mode == "mock":
            levels = ("보통", None)
        else:
            try:
                reading = await read_bus_boarding(get_client(), stop)
            except TimeoutError:
                crowding["status"] = "timeout"
            except FestivalSourceError:
                crowding["status"] = "failed"
            levels = tuple(arrival.crowding for arrival in reading.arrivals)
        crowd_arrivals = [
            {"arrival_order": order, "crowding": level}
            for order, level in enumerate(levels, start=1) if level is not None
        ]
        crowding.update(arrivals=crowd_arrivals)
        if crowd_arrivals and reading.fetched_at is not None:
            crowding["fetched_at"] = reading.fetched_at.isoformat()
        if crowd_arrivals:
            crowding["status"] = "available"
        if reading.route_id and os.environ.get("SEOUL_BUS_LOCATION_API_KEY", "").strip():
            reference = await _vehicle_reference(
                reading.route_id,
                BusCrowdingReading(levels, reading.fetched_at or get_client().now(), reading.route_id,
                                   reading.board_order, reading.vehicle_ids),
            )
            crowding["vehicle_reference"] = reference
            if reference["status"] in ("vehicle_matched", "distribution"):
                crowding["status"] = "available"

    boarding_arrivals = mock_boarding_arrivals("bus") if boarding_mock else [
        {"arrival_order": order, "bus_type": arrival.bus_type, "is_last": arrival.is_last}
        for order, arrival in enumerate(reading.arrivals, start=1)
    ]
    departures = (reading.last_departure,) if reading.last_departure else ()
    last_service = (
        mock_last_service("bus") if boarding_mock and not outside_seoul
        else _last_service(source, departures, unsupported=outside_seoul)
    )
    boarding = _boarding_leg(
        index, "bus", source, "available" if boarding_arrivals else "unknown", boarding_arrivals, last_service=last_service,
    )
    return crowding, boarding


async def _bus_evidence(
    provider: str, legs: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    bus_legs = [(index, leg) for index, leg in enumerate(legs) if leg.get("mode") == "bus"]
    if not bus_legs or provider == "kakao":
        return {"status": "unsupported"}, [
            _boarding_leg(index, "bus", _BUS_SOURCE, "unsupported", last_service=_last_service(
                _BUS_SOURCE, unsupported=True,
            )) for index, _ in bus_legs
        ]
    mode = os.environ.get("BUS_CROWD_PROVIDER", "mock")
    crowding_mode = mode if mode == "mock" or (mode == "real" and provider != "mock_adapter") else None
    boarding_mock = mode == "mock" or provider == "mock_adapter"
    pairs = await asyncio.gather(*(
        _bus_leg(index, leg, crowding_mode, boarding_mock) for index, leg in bus_legs
    ))
    crowding_legs = [crowding for crowding, _ in pairs]
    crowding = {"status": "unknown"}
    if crowding_mode is not None:
        crowding = {
            "status": _status(crowding_legs), "source": "mock" if mode == "mock" else _BUS_SOURCE,
            "is_mock": mode == "mock", "legs": crowding_legs,
        }
    return crowding, [boarding for _, boarding in pairs]


def _subway_line_name(value: str) -> str:
    return re.sub(r"^(?:수도권|서울|지하철|도시철도)+", "", normalize_station_name(value).casefold())


def _subway_direction(leg: dict[str, Any]) -> tuple[str, str, str] | None:
    raw_line = leg.get("line")
    stops = leg.get("stops")
    if not isinstance(raw_line, str) or not isinstance(stops, list) or len(stops) < 2:
        return None
    line_id = _SUBWAY_LINE_IDS.get(_subway_line_name(raw_line))
    board, following = stops[:2]
    if not line_id or not isinstance(board, dict) or not isinstance(following, dict):
        return None
    board_name = transit_arrivals.subway_station_key(normalize_station_name(board.get("name")))
    next_name = transit_arrivals.subway_station_key(normalize_station_name(following.get("name")))
    if not board_name or not next_name or board_name == next_name:
        return None
    return board_name, line_id, next_name


def _station_master_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    name = re.sub(r"\([^)]*\)$", "", normalize("NFKC", value).strip()).removesuffix("역")
    return "".join(char for char in name.casefold() if char.isalnum())


def _station_master_line(value: str) -> str:
    line = "".join(normalize("NFKC", value).split())
    line = re.sub(r"^(?:수도권|서울|지하철)+(?=[1-9]호선$)", "", line)
    return "".join(char for char in line.casefold() if char.isalnum())


def _coordinates_with_same_seoul_coverage(stations: list[dict[str, Any]]) -> tuple[float, float] | None:
    if len({_outside_seoul(station["lat"], station["lng"]) for station in stations}) == 1:
        first = stations[0]
        return first["lat"], first["lng"]
    return None


def _kakao_boarding_coordinates(leg: dict[str, Any]) -> tuple[float, float] | None:
    stops = leg.get("stops")
    if not isinstance(stops, list) or not stops or not isinstance(stops[0], dict):
        return None
    stop = stops[0]
    lat, lng = stop.get("lat"), stop.get("lng")
    if (
        type(lat) in (int, float) and type(lng) in (int, float)
        and -90 <= lat <= 90 and -180 <= lng <= 180
    ):
        return lat, lng

    name = _station_master_name(stop.get("name"))
    if not name:
        return None

    stations = [
        station for station in metro_station_access.load_stations()
        if _station_master_name(station["name"]) == name
    ]
    if not stations:
        return None
    coordinates = _coordinates_with_same_seoul_coverage(stations)
    if coordinates is not None:
        return coordinates

    raw_line = leg.get("line")
    if not isinstance(raw_line, str) or not (line := _station_master_line(raw_line)):
        return None
    matches = [station for station in stations if _station_master_line(station["line"]) == line]
    return _coordinates_with_same_seoul_coverage(matches)


async def _subway_trains(station: str) -> list[transit_arrivals.SubwayTrain]:
    try:
        async with asyncio.timeout(_SUBWAY_TIMEOUT_S):
            reading = await transit_arrivals.subway_arrivals(
                real_festival_info.get_service().source, station, retry=False,
            )
        return reading.trains
    except (TimeoutError, FestivalSourceError):
        return []


async def _subway_evidence(provider: str, legs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    subway_legs = [(index, leg) for index, leg in enumerate(legs) if leg.get("mode") == "subway"]
    if not subway_legs:
        return []
    client = subway_last_train.get_client()
    day = subway_last_train.service_day(client.now())
    day_type = subway_last_train.day_type(day)
    boarding_mock = provider == "mock_adapter" or not real_festival_info.uses_real_info("transit")
    kakao_unavailable = {}
    unsupported = set()
    for index, leg in subway_legs:
        if provider == "kakao":
            coordinates = _kakao_boarding_coordinates(leg)
            if coordinates is None:
                kakao_unavailable[index] = "unknown"
            elif _outside_seoul(*coordinates):
                kakao_unavailable[index] = "unsupported"
        elif _boarding_outside_seoul(leg):
            unsupported.add(index)

    results = {}
    for index, _ in subway_legs:
        if index in kakao_unavailable:
            status = kakao_unavailable[index]
            results[index] = _boarding_leg(
                index, "subway", _SUBWAY_SOURCE, status,
                last_service=_last_service(
                    subway_last_train.SOURCE, unsupported=status == "unsupported", day_type=day_type,
                ),
            )
            continue
        last_service = _last_service(subway_last_train.SOURCE, unsupported=index in unsupported, day_type=day_type)
        if boarding_mock and index not in unsupported:
            last_service = mock_last_service("subway")
        results[index] = _boarding_leg(
            index, "subway", "mock" if boarding_mock else _SUBWAY_SOURCE,
            "available" if boarding_mock else "unknown", mock_boarding_arrivals("subway") if boarding_mock else None,
            last_service=last_service,
        )

    if boarding_mock or not os.environ.get("SEOUL_SUBWAY_API_KEY", "").strip():
        return list(results.values())

    by_station: dict[str, list[tuple[int, str, str]]] = {}
    for index, leg in subway_legs:
        if index in kakao_unavailable:
            continue
        if direction := _subway_direction(leg):
            station, line_id, next_station = direction
            by_station.setdefault(station, []).append((index, line_id, next_station))
    station_trains = await asyncio.gather(*(_subway_trains(station) for station in by_station))

    async def attach_last_service(index: int, station: str, direction: str | None) -> None:
        try:
            async with asyncio.timeout(subway_last_train.TIMEOUT_S):
                departures = await client.departures(station, legs[index]["line"], direction, day)
        except TimeoutError:
            return
        results[index]["last_service"] = _last_service(subway_last_train.SOURCE, departures, day_type=day_type)

    schedule_lookups = []
    for (station, station_legs), trains in zip(by_station.items(), station_trains, strict=True):
        for index, line_id, next_station in station_legs:
            matching = [
                train for train in trains if train.arrival.line == line_id and train.next_station == next_station
            ]
            matching.sort(key=lambda train: (
                train.order if train.order is not None else float("inf"),
                train.arrival.eta_s if train.arrival.eta_s is not None else float("inf"),
            ))
            if matching:
                results[index].update(status="available", arrivals=[
                    {"arrival_order": order, "is_last": train.arrival.is_last}
                    for order, train in enumerate(matching[:2], start=1)
                ])
                if index not in unsupported:
                    schedule_lookups.append(attach_last_service(index, station, matching[0].arrival.direction))
    await asyncio.gather(*schedule_lookups)
    return list(results.values())




async def selected_candidate(
    body: dict[str, Any], candidate_id: str, live_candidates: list[dict[str, Any]] | None,
    secondary_identities: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    if body["route_status"] != "ready":
        return body
    candidates = body["route_candidates"]
    selected = next((candidate for candidate in candidates if candidate["candidate_id"] == candidate_id), None)
    if selected is None:
        raise ApiError(404, "ROUTE_CANDIDATE_NOT_FOUND", "선택한 경로 후보를 찾을 수 없어요.")
    # DB의 요약에 정류장 좌표가 없으면 일치 여부를 확인할 수 없다.
    live = next(
        (candidate for candidate in live_candidates or [] if candidate["candidate_id"] == candidate_id),
        selected,
    )
    provider = body["provider"]
    legs = live.get("legs") or []
    (default_crowding, bus_legs), subway_legs = await asyncio.gather(
        _bus_evidence(provider, legs), _subway_evidence(provider, legs),
    )
    if provider == "kakao" and secondary_identities is not None:
        crowding, kakao_bus_legs = await _kakao_evidence_with_boarding(secondary_identities.get(candidate_id, []))
        if kakao_bus_legs:
            bus_legs = kakao_bus_legs
    else:
        crowding = default_crowding
    boarding_legs = sorted([*bus_legs, *subway_legs], key=lambda leg: leg["leg_index"])
    boarding = {
        "status": _status(boarding_legs),
        "is_mock": provider == "mock_adapter" or any(leg["source"] == "mock" for leg in boarding_legs),
        "legs": boarding_legs,
    }
    updated = {**selected, "mode_evidence": {
        **selected.get("mode_evidence", {}), "bus_crowding": crowding, "boarding_info": boarding,
    }}
    return {
        **body,
        "route_candidates": [updated if candidate is selected else candidate for candidate in candidates],
    }


async def _vehicle_reference(route_id: str, reading: BusCrowdingReading | None = None) -> dict[str, Any]:
    # 별도 승인을 받은 위치 API 키가 없으면 공통 키로 추측 조회하지 않는다.
    if not os.environ.get("SEOUL_BUS_LOCATION_API_KEY", "").strip():
        return {"status": "unavailable", "reason": "location_key_missing"}
    try:
        client = get_client()
        snapshot = await read_bus_positions(client, route_id)
        fresh = fresh_vehicles(snapshot, client.now())
    except (TimeoutError,):
        return {"status": "timeout"}
    except FestivalSourceError as exc:
        return {"status": "timeout" if exc.timed_out else "failed"}
    except OSError:
        return {"status": "failed"}
    counts = Counter(vehicle.crowding for vehicle in fresh if vehicle.crowding is not None)
    distribution = {level: counts[level] for level in ("여유", "보통", "혼잡", "매우혼잡") if counts[level]}
    reference: dict[str, Any] = {
        "source": "seoul_bus_location_15000332",
        "status": "distribution" if distribution else "unobserved",
        "scope": "route_running_vehicles", "route_id_basis": "verified_arrival" if reading else "inferred_bis",
        "observed_vehicle_count": len(fresh), "crowding_vehicle_count": sum(counts.values()),
        "distribution": distribution, "fetched_at": snapshot.fetched_at.isoformat(),
        "latest_observed_at": max((vehicle.observed_at for vehicle in fresh), default=None),
    }
    if reference["latest_observed_at"] is not None:
        reference["latest_observed_at"] = reference["latest_observed_at"].isoformat()
    if reading is not None and reading.board_order is not None:
        by_id = {vehicle.vehicle_id: vehicle for vehicle in fresh}
        matched = []
        for order, vehicle_id in enumerate(reading.vehicle_ids, start=1):
            vehicle = by_id.get(vehicle_id or "")
            if vehicle is not None and vehicle.section_order <= reading.board_order and vehicle.crowding:
                matched.append({"arrival_order": order, "crowding": vehicle.crowding,
                                "observed_at": vehicle.observed_at.isoformat()})
        if matched:
            reference.update(status="vehicle_matched", scope="arrival_vehicle", matched_arrivals=matched)
    return reference



async def _leg_crowding(leg_index: int, leg: dict[str, Any], mock: bool) -> dict[str, Any]:
    stop = _boarding_stop(leg)
    if stop is None:
        return {"leg_index": leg_index, "status": "unknown"}
    # 서울 정류장 공급원 범위 밖의 좌표는 조회하지 않는다.
    if not (37.4 <= stop.lat <= 37.75 and 126.7 <= stop.lng <= 127.3):
        return {"leg_index": leg_index, "status": "unsupported"}
    fetched_at = None
    try:
        if mock:
            levels = ("보통", None)
        else:
            reading = await read_crowding(get_client(), stop)
            levels = reading.levels
            fetched_at = reading.fetched_at.isoformat()
    except TimeoutError:
        return {"leg_index": leg_index, "status": "timeout", "arrivals": []}
    except FestivalSourceError:
        return {"leg_index": leg_index, "status": "failed", "arrivals": []}
    arrivals = [
        {"arrival_order": order, "crowding": level}
        for order, level in enumerate(levels, start=1) if level is not None
    ]
    result = {
        "leg_index": leg_index,
        "status": "available" if arrivals else "unknown",
        "arrivals": arrivals,
        "fetched_at": fetched_at,
    }
    if not mock and reading.route_id and os.environ.get("SEOUL_BUS_LOCATION_API_KEY", "").strip():
        result["vehicle_reference"] = await _vehicle_reference(reading.route_id, reading)
        if result["vehicle_reference"]["status"] in ("vehicle_matched", "distribution"):
            result["status"] = "available"
    return result



async def _evidence(provider: str, candidate: dict[str, Any]) -> dict[str, Any]:
    bus_legs = [(index, leg) for index, leg in enumerate(candidate.get("legs") or []) if leg.get("mode") == "bus"]
    if provider == "kakao" or not bus_legs:
        return {"status": "unsupported"}
    mode = os.environ.get("BUS_CROWD_PROVIDER", "mock")
    if mode not in ("mock", "real") or (provider == "mock_adapter" and mode == "real"):
        return {"status": "unknown"}
    mock = mode == "mock"
    legs = await asyncio.gather(*(_leg_crowding(index, leg, mock) for index, leg in bus_legs))
    statuses = {leg["status"] for leg in legs}
    status = next((name for name in ("available", "timeout", "failed", "unknown", "unsupported")
                   if name in statuses), "unknown")
    return {"status": status, "source": "mock" if mock else "seoul_bus_15000314", "is_mock": mock, "legs": legs}



async def _kakao_evidence(identities: list[dict[str, Any]]) -> dict[str, Any]:
    crowding, _ = await _kakao_evidence_with_boarding(identities)
    return crowding


async def _kakao_evidence_with_boarding(identities: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    mode = os.environ.get("BUS_CROWD_PROVIDER", "mock")
    if mode != "real":
        return {"status": "unknown", "source": "mock", "is_mock": True}, []

    async def one(identity: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        index = identity["leg_index"]
        if identity.get("status") != "identified":
            return (
                {"leg_index": index, "status": "unknown", "reason": identity.get("reason")},
                _boarding_leg(index, "bus", "seoul_bus_bis_verified", "unknown",
                              last_service=_last_service("seoul_bus_bis_verified")),
            )
        route_id = identity["route_id"]
        try:
            reading = await read_verified_arrivals(
                get_client(), route_id, identity["board_stop_id"],
                identity["next_stop_id"], identity["alight_stop_id"],
            )
        except (OSError, FestivalSourceError) as exc:
            st = "timeout" if isinstance(exc, TimeoutError) or getattr(exc, "timed_out", False) else "failed"
            return (
                {"leg_index": index, "status": st, "arrivals": []},
                _boarding_leg(index, "bus", "seoul_bus_bis_verified", st,
                              last_service=_last_service("seoul_bus_bis_verified")),
            )
        arrivals = [{"arrival_order": order, "crowding": level}
                    for order, level in enumerate(reading.levels, start=1) if level is not None]
        result: dict[str, Any] = {"leg_index": index, "status": "available" if arrivals else "unknown",
                                  "arrivals": arrivals, "fetched_at": reading.fetched_at.isoformat(),
                                  "route_id_basis": identity.get("basis")}
        if os.environ.get("SEOUL_BUS_LOCATION_API_KEY", "").strip():
            reference = await _vehicle_reference(route_id, reading if reading.route_id else None)
            result["vehicle_reference"] = reference
            if reference["status"] in ("vehicle_matched", "distribution"):
                result["status"] = "available"
        boarding_arrivals = [
            {"arrival_order": order, "bus_type": arrival.bus_type, "is_last": arrival.is_last}
            for order, arrival in enumerate(reading.arrivals, start=1)
        ]
        departures = (reading.last_departure,) if reading.last_departure else ()
        boarding = _boarding_leg(
            index, "bus", "seoul_bus_bis_verified",
            "available" if boarding_arrivals else "unknown",
            boarding_arrivals,
            last_service=_last_service("seoul_bus_bis_verified", departures),
        )
        return result, boarding

    # Only identical verified route and ordered stop tuples share a reading.
    shared = {}

    async def read_once(item):
        if item.get("status") != "identified":
            return await one(item)
        key = tuple(item.get(k) for k in ("route_id", "board_stop_id", "next_stop_id", "alight_stop_id"))
        if not all(key):
            return (
                {"leg_index": item["leg_index"], "status": "unknown", "reason": "incomplete_bis_identity"},
                _boarding_leg(item["leg_index"], "bus", "seoul_bus_bis_verified", "unknown",
                              last_service=_last_service("seoul_bus_bis_verified")),
            )
        if key not in shared:
            shared[key] = asyncio.create_task(one(item))
        crowd, board = await shared[key]
        return {**crowd, "leg_index": item["leg_index"]}, {**board, "leg_index": item["leg_index"]}

    pairs = await asyncio.gather(*(read_once(item) for item in identities))
    legs = [crowd for crowd, _ in pairs]
    board_legs = [board for _, board in pairs]
    statuses = {item["status"] for item in legs}
    status = next((name for name in ("available", "timeout", "failed", "unknown") if name in statuses), "unknown")
    return {"status": status, "source": "seoul_bus_bis_verified", "is_mock": False, "legs": legs}, board_legs
