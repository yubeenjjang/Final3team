"""선택한 귀가 후보의 버스 구간에 차내 혼잡을 표시한다."""

import asyncio
import os
from collections import Counter
from typing import Any

from api.errors import ApiError
from api.providers.bus_crowding import (
    BoardingStop, BusCrowdingReading, fresh_vehicles, read_bus_positions, read_crowding,
    read_verified_arrivals, route_number, stop_name,
)
from api.providers.festival_source import FestivalSource, FestivalSourceError
from api.services import real_festival_info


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
    mode = os.environ.get("BUS_CROWD_PROVIDER", "mock")
    if mode != "real":
        return {"status": "unknown", "source": "mock", "is_mock": True}

    async def one(identity: dict[str, Any]) -> dict[str, Any]:
        index = identity["leg_index"]
        if identity.get("status") != "identified":
            return {"leg_index": index, "status": "unknown", "reason": identity.get("reason")}
        route_id = identity["route_id"]
        try:
            reading = await read_verified_arrivals(
                get_client(), route_id, identity["board_stop_id"],
                identity["next_stop_id"], identity["alight_stop_id"],
            )
        except (TimeoutError, FestivalSourceError) as exc:
            return {"leg_index": index, "status": "timeout" if isinstance(exc, TimeoutError) or
                    getattr(exc, "timed_out", False) else "failed", "arrivals": []}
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
        return result

    legs = await asyncio.gather(*(one(item) for item in identities))
    statuses = {item["status"] for item in legs}
    status = next((name for name in ("available", "timeout", "failed", "unknown") if name in statuses), "unknown")
    return {"status": status, "source": "seoul_bus_bis_verified", "is_mock": False, "legs": legs}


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
    crowding = (await _kakao_evidence(secondary_identities.get(candidate_id, []))
                if body["provider"] == "kakao" and secondary_identities is not None
                else await _evidence(body["provider"], live))
    updated = {**selected, "mode_evidence": {**selected.get("mode_evidence", {}), "bus_crowding": crowding}}
    return {
        **body,
        "route_candidates": [updated if candidate is selected else candidate for candidate in candidates],
    }
