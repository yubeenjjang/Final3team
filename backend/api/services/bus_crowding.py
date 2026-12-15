"""선택한 귀가 후보에 차내 혼잡과 버스·지하철 승차 정보를 붙인다."""

import asyncio
import os
import re
from functools import lru_cache
from typing import Any

from api.errors import ApiError
from api.providers import transit_arrivals
from api.providers.bus_crowding import BoardingStop, BusArrival, read_bus_arrivals, route_number, stop_name
from api.providers.festival_source import FestivalSource, FestivalSourceError
from api.services import real_festival_info
from api.services.metro_accessibility import normalize_station_name
from api.services.mock_routes import mock_boarding_arrivals

_BUS_SOURCE = "seoul_bus_15000314"
_SUBWAY_SOURCE = "seoul_subway_realtime"
_SUBWAY_TIMEOUT_S = 3
_SUBWAY_LINE_IDS = {
    **{f"{n}호선": str(1000 + n) for n in range(1, 10)},
    "중앙선": "1061", "경의중앙선": "1063", "공항철도": "1065", "경춘선": "1067",
    "수인분당선": "1075", "신분당선": "1077", "경강선": "1081", "우이신설선": "1092",
    "서해선": "1093", "gtx-a": "1032",
}


@lru_cache(maxsize=1)
def get_client() -> FestivalSource:
    return FestivalSource()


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
    if "available" in statuses:
        return "available"
    return "unknown" if "unknown" in statuses else "unsupported"


def _boarding_leg(
    index: int, mode: str, source: str, status: str, arrivals: list[dict[str, object]] | None = None,
) -> dict[str, Any]:
    return {"leg_index": index, "mode": mode, "status": status, "source": source, "arrivals": arrivals or []}


async def _bus_leg(
    index: int, leg: dict[str, Any], crowding_mode: str | None, boarding_mock: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    stop = _boarding_stop(leg)
    source = "mock" if boarding_mock else _BUS_SOURCE
    if stop is not None and not (37.4 <= stop.lat <= 37.75 and 126.7 <= stop.lng <= 127.3):
        return {"leg_index": index, "status": "unsupported"}, _boarding_leg(index, "bus", source, "unsupported")

    readings: tuple[BusArrival, ...] = ()
    crowding: dict[str, Any] = {"leg_index": index, "status": "unknown"}
    if stop is not None and crowding_mode is not None:
        if crowding_mode == "mock":
            levels = ("보통", None)
        else:
            try:
                readings = await read_bus_arrivals(get_client(), stop)
            except (TimeoutError, FestivalSourceError):
                pass
            levels = tuple(arrival.crowding for arrival in readings)
        crowd_arrivals = [
            {"arrival_order": order, "crowding": level}
            for order, level in enumerate(levels, start=1) if level is not None
        ]
        crowding.update(status="available" if crowd_arrivals else "unknown", arrivals=crowd_arrivals)

    boarding_arrivals = mock_boarding_arrivals("bus") if boarding_mock else [
        {"arrival_order": order, "bus_type": reading.bus_type, "is_last": reading.is_last}
        for order, reading in enumerate(readings, start=1)
    ]
    boarding = _boarding_leg(index, "bus", source, "available" if boarding_arrivals else "unknown", boarding_arrivals)
    return crowding, boarding


async def _bus_evidence(
    provider: str, legs: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    bus_legs = [(index, leg) for index, leg in enumerate(legs) if leg.get("mode") == "bus"]
    if not bus_legs or provider == "kakao":
        return {"status": "unsupported"}, [
            _boarding_leg(index, "bus", _BUS_SOURCE, "unsupported") for index, _ in bus_legs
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


def _subway_direction(leg: dict[str, Any]) -> tuple[str, str, str] | None:
    raw_line = leg.get("line")
    stops = leg.get("stops")
    if not isinstance(raw_line, str) or not isinstance(stops, list) or len(stops) < 2:
        return None
    line = re.sub(r"^(?:수도권|서울|지하철|도시철도)+", "", normalize_station_name(raw_line).casefold())
    line_id = _SUBWAY_LINE_IDS.get(line)
    board, following = stops[:2]
    if not line_id or not isinstance(board, dict) or not isinstance(following, dict):
        return None
    board_name = transit_arrivals.subway_station_key(normalize_station_name(board.get("name")))
    next_name = transit_arrivals.subway_station_key(normalize_station_name(following.get("name")))
    if not board_name or not next_name or board_name == next_name:
        return None
    return board_name, line_id, next_name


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
    mode = os.environ.get("TRANSIT_PROVIDER", "mock")
    if mode == "mock" or provider == "mock_adapter":
        return [
            _boarding_leg(index, "subway", "mock", "available", mock_boarding_arrivals("subway"))
            for index, _ in subway_legs
        ]

    results = {index: _boarding_leg(index, "subway", _SUBWAY_SOURCE, "unknown") for index, _ in subway_legs}
    if mode != "real" or not os.environ.get("SEOUL_SUBWAY_API_KEY", "").strip():
        return list(results.values())

    by_station: dict[str, list[tuple[int, str, str]]] = {}
    for index, leg in subway_legs:
        if direction := _subway_direction(leg):
            station, line_id, next_station = direction
            by_station.setdefault(station, []).append((index, line_id, next_station))
    station_trains = await asyncio.gather(*(_subway_trains(station) for station in by_station))
    for station_legs, trains in zip(by_station.values(), station_trains, strict=True):
        for index, line_id, next_station in station_legs:
            matching = [
                train for train in trains if train.arrival.line == line_id and train.next_station == next_station
            ]
            matching.sort(key=lambda train: (
                train.order if train.order is not None else float("inf"),
                train.arrival.eta_s if train.arrival.eta_s is not None else float("inf"),
            ))
            if matching:
                results[index] = _boarding_leg(index, "subway", _SUBWAY_SOURCE, "available", [
                    {"arrival_order": order, "is_last": train.arrival.is_last}
                    for order, train in enumerate(matching[:2], start=1)
                ])
    return list(results.values())


async def selected_candidate(
    body: dict[str, Any], candidate_id: str, live_candidates: list[dict[str, Any]] | None,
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
    (crowding, bus_legs), subway_legs = await asyncio.gather(
        _bus_evidence(provider, legs), _subway_evidence(provider, legs),
    )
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
