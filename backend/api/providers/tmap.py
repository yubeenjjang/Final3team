import logging
from datetime import datetime
from typing import Any

import httpx2

from api.providers.route_base import (
    KST,
    ProviderError,
    ProviderResult,
    RouteProviderClient,
    RouteQuery,
    as_kst,
    make_candidate,
    minutes,
)

_URL = httpx2.URL(scheme="https", host="apis.openapi.sk.com", path="/transit/routes")
SERVICE_ENDED_NOTICE = "운행이 끝난 구간이 있어요"
# 대중교통 API의 count 최대값(문서 기준 1~10). 개수와 관계없이 호출 1회로 센다.
# 받은 후보 전부를 칩별 추천(빠른·도보·환승·혼잡·이동 편한)의 비교 대상으로 쓴다.
MAX_ROUTE_CANDIDATES = 10
_EXCLUDED_ROUTES_NOTICE = "지금 운행하지 않는 노선이 있는 경로 {count}개는 뺐어요"
_SERVICE_STATUS = {"0": False, "1": True}
_logger = logging.getLogger(__name__)


class TmapClient(RouteProviderClient):
    provider = "tmap"
    _key_env = "TMAP_APP_KEY"
    _timeout = 5.0

    def query(self, query: RouteQuery) -> ProviderResult:
        queried_at = datetime.now(KST).isoformat()
        start_lat, start_lng = query.origin
        end_lat, end_lng = query.destination
        params: dict[str, object] = {
            "startX": start_lng,
            "startY": start_lat,
            "endX": end_lng,
            "endY": end_lat,
            "count": MAX_ROUTE_CANDIDATES,
            "lang": 0,
            "format": "json",
        }
        if query.depart_at is not None:
            params["searchDttm"] = as_kst(query.depart_at).strftime("%Y%m%d%H%M")
        status, body = self._request_json(
            "POST",
            _URL,
            json=params,
            headers={
                "appKey": self._key,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        itineraries = _itineraries(status, body)
        candidates = []
        for entry in itineraries[:MAX_ROUTE_CANDIDATES]:
            try:
                candidates.append(_candidate(len(candidates) + 1, entry))
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                # 한 후보의 필드가 잘못돼도 다른 정상 경로는 계속 사용한다.
                continue
        if not candidates:
            raise ProviderError("temporary", self.provider)
        available = [candidate for candidate, _ in candidates if candidate["service_running"] is not False]
        excluded = [lines for candidate, lines in candidates if candidate["service_running"] is False]
        for lines in excluded:
            _logger.info(
                "TMAP 운행 안 함 후보 제외: %d개 중 %d개 — [%s]",
                len(candidates),
                len(excluded),
                ", ".join(f"{mode} {name.replace(self._key, '[가림]')}" for mode, name in lines),
            )
        if not available:
            raise ProviderError("service_ended", self.provider)
        notices = [_EXCLUDED_ROUTES_NOTICE.format(count=len(excluded))] if excluded else []
        return ProviderResult(self.provider, "primary", queried_at, available, notices)


def _itineraries(status: int, body: dict[str, Any]) -> list[dict[str, Any]]:
    result = body.get("result")
    code = str(result.get("status")) if isinstance(result, dict) else ""
    if status == 400:
        kind = "region" if code == "23" else "bad_request"
        raise ProviderError(kind, "tmap")
    if code == "11":
        raise ProviderError("too_close", "tmap")
    if code in ("12", "13", "14"):
        raise ProviderError("no_result", "tmap")

    metadata = body.get("metaData")
    plan = metadata.get("plan") if isinstance(metadata, dict) else None
    itineraries = plan.get("itineraries") if isinstance(plan, dict) else None
    if not itineraries:
        raise ProviderError("no_result", "tmap")
    if not isinstance(itineraries, list):
        raise ProviderError("temporary", "tmap")
    return itineraries


def _path(leg: dict[str, Any]) -> list[list[float]]:
    linestring = (leg.get("passShape") or {}).get("linestring")
    if not linestring:
        linestring = " ".join(step.get("linestring") or "" for step in leg.get("steps") or [])
    return [
        [round(float(lat), 6), round(float(lng), 6)]
        for lng, lat in (point.split(",") for point in linestring.split())
    ]


def _stop(station: dict[str, Any]) -> dict[str, object]:
    stop = {"name": station["stationName"]}
    if station.get("stationID") is not None:
        stop["id"] = station["stationID"]
    if station.get("lat") is not None:
        stop["lat"] = float(station["lat"])
    if station.get("lon") is not None:
        stop["lng"] = float(station["lon"])
    return stop


def _leg(leg: dict[str, Any]) -> tuple[dict[str, Any], bool | None]:
    normalized = {
        "mode": {"WALK": "walk", "BUS": "bus", "SUBWAY": "subway"}[leg["mode"]],
        "duration_min": minutes(leg["sectionTime"]),
        "path": _path(leg),
    }
    if leg["mode"] in ("BUS", "SUBWAY"):
        normalized["transit_id_source"] = "tmap"
    if leg["mode"] == "BUS" and isinstance(leg.get("routeId"), (str, int)):
        normalized["route_id"] = str(leg["routeId"])
    if leg["mode"] == "BUS" and isinstance(leg.get("distance"), (int, float)) and leg["distance"] > 0:
        normalized["distance_m"] = leg["distance"]
    running, line = _leg_service(leg)
    if line:
        normalized["line"] = line
    stop_list = leg.get("passStopList") or {}
    stations = stop_list.get("stationList")
    if stations is None:
        stations = stop_list.get("stations")
    if stations is not None:
        normalized["stops"] = [_stop(station) for station in stations]
    return normalized, running


def _leg_service(leg: dict[str, Any]) -> tuple[bool | None, str | None]:
    line = leg.get("route")
    primary = _SERVICE_STATUS.get(str(leg.get("service")))
    if leg["mode"] == "WALK" or primary is True:
        return True, line
    if primary is False:
        line = None

    statuses = [primary]
    for key in ("Lane", "lane"):
        lanes = leg.get(key)
        if lanes is None:
            continue
        if not isinstance(lanes, list):
            statuses.append(None)
            continue
        for lane in lanes:
            status = _SERVICE_STATUS.get(str(lane.get("service"))) if isinstance(lane, dict) else None
            statuses.append(status)
            if status is True:
                name = lane.get("route")
                if isinstance(name, str) and name.strip():
                    return True, name

    if True in statuses:
        return True, None
    if None in statuses:
        return None, line
    return False, None


def _log_line_name(leg: dict[str, Any]) -> str:
    for field in ("route", "line"):
        name = leg.get(field)
        if isinstance(name, str) and name.strip():
            return " ".join(name.split())
    return "알 수 없음"


def _candidate(index: int, entry: dict[str, Any]) -> tuple[dict[str, object], list[tuple[str, str]]]:
    legs = [_leg(leg) for leg in entry["legs"]]
    statuses = {running for _, running in legs}
    running = None if None in statuses else True
    if False in statuses:
        running = False
    candidate = make_candidate(
        index,
        duration_min=minutes(entry["totalTime"]),
        distance_m=entry["totalDistance"],
        walk_m=entry["totalWalkDistance"],
        transfers=entry["transferCount"],
        fare_krw=entry["fare"]["regular"]["totalFare"],
        legs=[leg for leg, _ in legs],
        service_running=running,
        bus_crowding={"status": "unverified", "reason": "버스 혼잡을 확인하지 않았어요."},
    )
    ended_lines = [
        (leg["mode"], _log_line_name(raw_leg))
        for raw_leg, (leg, service_running) in zip(entry["legs"], legs)
        if service_running is False
    ]
    return candidate, ended_lines
