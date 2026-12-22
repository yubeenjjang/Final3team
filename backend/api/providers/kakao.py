import re
import os
from math import isfinite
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
from api.providers.quota import QuotaGuard
from api.providers.kakao_walk import enrich_access_walks

_BASE_URL = httpx2.URL(scheme="https", host="dapi.kakao.com")
# 카카오는 개수 지정 없이 찾은 경로를 모두 준다(서울 시내 예: 14개). 응답 크기만 제한하고
# 받은 후보 전부를 칩별 추천의 비교 대상으로 쓴다. 호출은 1회 그대로다.
MAX_ROUTE_CANDIDATES = 20
# 실제 응답에서 첫·끝 접근 도보 step이 빠질 수 있다. 제공된 도보 step만 집계한다.
# 카카오는 출발 시각을 받지 않아 낮에도 심야 전용 버스(예: "N73(심야)") 경로를 섞어 준다.
# 심야 노선은 늦은 밤~새벽에만 다니므로, 확실한 낮 시간(06~22시 KST)에 출발하면 그 경로를 뺀다.
# 경계 시간대(22시~다음 날 6시)는 운행 여부를 알 수 없어 그대로 둔다(TMAP의 운행 안 함 제외와 같은 취지).
_DAYTIME_START_HOUR = 6
_DAYTIME_END_HOUR = 22
_NIGHT_BUS_NAME = re.compile(r"^N\d|\(심야\)")
_NIGHT_BUS_EXCLUDED_NOTICE = "지금 운행하지 않는 심야버스 경로 {count}개는 뺐어요"
_NOTICES = (
    "2차 공급원(카카오맵) 결과예요. 이 결과는 저장하지 않아 다시 보려면 새로 조회해야 해요.",
    "첫·끝 도보 경로선이 없을 수 있어요. 표시된 도보 거리는 카카오가 제공한 구간만 포함해요",
    "막차 확인 불가",
)
_METROPOLITAN_CITIES = {"서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종"}
_PROVINCES = {
    "경기": "경기도", "강원": "강원도", "충북": "충청북도", "충남": "충청남도",
    "전북": "전라북도", "전남": "전라남도", "경북": "경상북도", "경남": "경상남도",
    "제주": "제주도",
}
_REGION_NAMES = {**_PROVINCES, **{name: name for name in _PROVINCES.values()},
                 "강원특별자치도": "강원도", "전북특별자치도": "전라북도", "제주특별자치도": "제주도"}
_REGION_NAMES.update({
    f"{city}{suffix}": city for city in _METROPOLITAN_CITIES
    for suffix in ("", "특별시", "광역시", "특별자치시")
})
_REGION_NAMES.update({f"{city}시": city for city in _METROPOLITAN_CITIES - {"광주"}})


def _municipality(address: str) -> tuple[str | None, tuple[str, ...]]:
    parts = address.replace(",", " ").split()
    region = _REGION_NAMES.get(parts[0]) if parts else None
    local = parts[1:] if region else parts
    if not local or not re.fullmatch(r"[가-힣]+[시군구]", local[0]):
        return region, ()
    if local[0].endswith("시") and len(local) > 1 and re.fullmatch(r"[가-힣]+구", local[1]):
        return region, tuple(local[:2])
    return region, (local[0],)


def _same_municipality(query: str, result: str) -> bool:
    region, local = _municipality(query)
    result_region, result_local = _municipality(result)
    return (
        (bool(local) or region in _METROPOLITAN_CITIES)
        and (region is None or region == result_region)
        and result_local[:len(local)] == local
    )


class KakaoClient(RouteProviderClient):
    provider = "kakao"
    _key_env = "KAKAO_REST_API_KEY"
    _timeout = 3.0

    def query_car(self, query: RouteQuery) -> ProviderResult:
        start_lat, start_lng = query.origin
        end_lat, end_lng = query.destination
        _, body = self._request_json(
            "GET", httpx2.URL("https://apis-navi.kakaomobility.com/v1/directions"),
            headers={"Authorization": f"KakaoAK {self._key}"},
            params={"origin": f"{start_lng},{start_lat}", "destination": f"{end_lng},{end_lat}",
                    "alternatives": "true", "priority": "RECOMMEND"},
        )
        candidates = []
        for route in body.get("routes", []):
            if route.get("result_code") != 0:
                continue
            summary = route["summary"]
            path = []
            for section in route.get("sections", []):
                for road in section.get("roads", []):
                    vertices = road.get("vertexes", [])
                    path.extend([[float(vertices[i + 1]), float(vertices[i])]
                                 for i in range(0, len(vertices) - 1, 2)])
            if len(path) < 2:
                continue
            duration = minutes(summary["duration"])
            candidate = make_candidate(
                len(candidates) + 1, duration_min=duration, distance_m=summary["distance"],
                walk_m=None, transfers=0, fare_krw=None,
                legs=[{"mode": "car", "duration_min": duration, "path": path}],
                service_running=None, bus_crowding={},
            )
            candidate["summary"] = "자동차 · 카카오 길찾기"
            candidates.append(candidate)
        if not candidates:
            raise ProviderError("no_result", self.provider)
        return ProviderResult(self.provider, "secondary", datetime.now(KST).isoformat(), candidates[:3],
                              ["카카오 자동차 길찾기 결과입니다. 대중교통·도보 경로가 아닙니다.",
                               "경로는 저장하지 않으며 새로 조회하면 API가 다시 호출됩니다."])

    def query(self, query: RouteQuery) -> ProviderResult:
        queried_at = datetime.now(KST).isoformat()
        start_lat, start_lng = query.origin
        end_lat, end_lng = query.destination
        body = self._get(
            "/v2/routing/publictraffic",
            {"start_x": start_lng, "start_y": start_lat, "end_x": end_lng, "end_y": end_lat},
        )
        status = body.get("status")
        if status == "INVALID_REQUEST":
            raise ProviderError("bad_request", self.provider)
        if status in ("NO_RESULTS", "STARTNODES_NULL", "ENDNODES_NULL", "EQUAL_POINTS"):
            raise ProviderError("no_result", self.provider)
        routes = body.get("routes")
        if not routes:
            raise ProviderError("no_result", self.provider)
        if not isinstance(routes, list):
            raise ProviderError("temporary", self.provider)
        candidates = []
        for entry in routes:
            try:
                candidates.append(_candidate(len(candidates) + 1, entry))
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                # 한 후보의 필드가 잘못돼도 다른 정상 경로는 계속 사용한다.
                continue
            if len(candidates) == MAX_ROUTE_CANDIDATES:
                break
        if not candidates:
            raise ProviderError("temporary", self.provider)
        notices = list(_NOTICES)
        depart_at = as_kst(query.depart_at) if query.depart_at is not None else datetime.now(KST)
        if _DAYTIME_START_HOUR <= depart_at.hour < _DAYTIME_END_HOUR:
            daytime = [candidate for candidate in candidates if not _uses_night_only_bus(candidate)]
            excluded = len(candidates) - len(daytime)
            # 전부 심야 노선이면 판단 근거가 부족하므로 지우지 않고 그대로 둔다.
            if excluded and daytime:
                candidates = daytime
                notices.append(_NIGHT_BUS_EXCLUDED_NOTICE.format(count=excluded))
        if (not query.defer_festival_walk and
                os.environ.get("KAKAO_ACCESS_WALK_ENABLED", "false").lower() == "true"):
            try:
                enrich_access_walks(candidates, query.origin, query.destination, self._get, QuotaGuard(),
                                    festival_side=query.festival_side)
            except (OSError, ValueError):
                # Optional evidence must not turn a valid transit route into an error.
                pass
        return ProviderResult(self.provider, "secondary", queried_at, candidates, notices)

    def search_place(self, query: str) -> tuple[float, float, str]:
        body = self._get("/v2/local/search/keyword.json", {"query": query, "size": 1})
        documents = body.get("documents")
        if not documents:
            raise ProviderError("no_result", self.provider)
        try:
            return float(documents[0]["y"]), float(documents[0]["x"]), query
        except (KeyError, OverflowError, TypeError, ValueError):
            pass
        raise ProviderError("temporary", self.provider)

    def search_address(self, address: str) -> tuple[float, float]:
        normalized = " ".join(address.split())
        body = self._get("/v2/local/search/address.json", {"query": normalized, "size": 5})
        documents = body.get("documents")
        if not isinstance(documents, list) or not documents or not isinstance(documents[0], dict):
            raise ProviderError("no_result", self.provider)

        region, local = _municipality(normalized)
        if region is not None or local:
            document = documents[0]
            if not any(
                _same_municipality(normalized, part["address_name"])
                for part in (document.get("road_address"), document.get("address"), document)
                if isinstance(part, dict) and isinstance(part.get("address_name"), str)
            ):
                raise ProviderError("no_result", self.provider)
            try:
                return float(document["y"]), float(document["x"])
            except (KeyError, OverflowError, TypeError, ValueError):
                raise ProviderError("temporary", self.provider) from None

        valid_docs: list[tuple[float, float, str]] = []
        seen_names: set[str] = set()
        for doc in documents:
            if not isinstance(doc, dict):
                continue
            try:
                lat, lng = float(doc["y"]), float(doc["x"])
            except (KeyError, OverflowError, TypeError, ValueError):
                raise ProviderError("temporary", self.provider) from None
            name = (
                (doc.get("road_address") or {}).get("address_name")
                or (doc.get("address") or {}).get("address_name")
                or doc.get("address_name")
                or f"{lat:.6f},{lng:.6f}"
            )
            if name not in seen_names:
                seen_names.add(name)
                valid_docs.append((lat, lng, str(name)))
        if not valid_docs:
            raise ProviderError("no_result", self.provider)
        if len(valid_docs) > 1:
            raise ProviderError("ambiguous_address", self.provider, "여러 주소가 검색되었어요. 시·구를 함께 입력해 주세요.")
        return valid_docs[0][0], valid_docs[0][1]

    def _get(self, path: str, params: dict[str, str | float | int]) -> dict[str, Any]:
        status, body = self._request_json(
            "GET",
            _BASE_URL.copy_with(path=path),
            params=params,
            headers={"Authorization": f"KakaoAK {self._key}"},
        )
        if status == 400:
            kind = "quota" if body.get("code") in (-10, "-10") else "bad_request"
            raise ProviderError(kind, self.provider)
        return body


def _leg(step: dict[str, Any]) -> dict[str, Any]:
    properties = step["properties"]
    normalized = {
        "mode": {
            "WALK": "walk", "WALKING": "walk", "BUS": "bus", "SUBWAY": "subway",
        }[properties["type"]],
        "duration_min": minutes(properties["time"]),
        "path": [[float(lat), float(lng)] for lng, lat in (step.get("path") or {}).get("points", [])],
    }
    if (normalized["mode"] == "bus" and type(properties.get("distance")) in (int, float)
            and isfinite(properties["distance"]) and properties["distance"] > 0):
        normalized["distance_m"] = properties["distance"]
    if (normalized["mode"] == "walk" and type(properties.get("distance")) in (int, float)
            and isfinite(properties["distance"]) and properties["distance"] >= 0):
        normalized["distance_m"] = properties["distance"]
    vehicles = properties.get("vehicles")
    if vehicles and vehicles[0].get("name"):
        normalized["line"] = vehicles[0]["name"]
    if vehicles and isinstance(vehicles[0].get("type"), str) and vehicles[0]["type"].strip():
        normalized["vehicle_type"] = vehicles[0]["type"].strip()
    stops = properties.get("stops")
    if stops is not None:
        normalized["stops"] = [{"name": stop["name"]} for stop in stops]
    return normalized


def _uses_night_only_bus(candidate: dict[str, object]) -> bool:
    legs = candidate.get("legs")
    return any(
        isinstance(leg, dict) and leg.get("mode") == "bus"
        and isinstance(leg.get("line"), str) and _NIGHT_BUS_NAME.search(leg["line"].strip()) is not None
        for leg in (legs if isinstance(legs, list) else [])
    )


def _candidate(
    index: int,
    route: dict[str, Any],
) -> dict[str, object]:
    properties = route["properties"]
    fare = properties["fare"]
    # min/max만 있는 요금은 확정 금액이 아니므로 화면에 숫자를 표시하지 않는다.
    fare_value = fare.get("value")
    steps = route["steps"]
    walk_steps = [step["properties"] for step in steps
                  if step["properties"]["type"] in {"WALK", "WALKING"}]
    distances = [step.get("distance") for step in walk_steps]
    # Kakao omits first/last walking sections. Compare only reported sections;
    # missing walking data must not turn into an artificial zero-distance winner.
    walk_m = (round(sum(distances)) if distances and all(
        type(value) in (int, float) and isfinite(value) and value >= 0
        for value in distances
    ) else None)
    candidate = make_candidate(
        index,
        duration_min=minutes(properties["totalTime"]),
        distance_m=properties["totalDistance"],
        walk_m=walk_m,
        transfers=properties["transfers"],
        fare_krw=fare_value if type(fare_value) is int else None,
        legs=[_leg(step) for step in steps],
        service_running=None,
        bus_crowding={"status": "unsupported", "reason": "2차 공급원은 버스 혼잡 근거를 주지 않아요"},
    )
    # A transit-to-transit transition can have unreported walking even when
    # first and last access walks are present. This is a diagnostic only.
    unverified_transfers = sum(
        1 for before, after in zip(candidate["legs"], candidate["legs"][1:])
        if before["mode"] in {"bus", "subway"} and after["mode"] in {"bus", "subway"}
    ) if properties["transfers"] > 0 else 0
    candidate["walk_m_scope"] = ("provided_segments_only" if steps and (
        steps[0]["properties"]["type"] not in ("WALK", "WALKING") or
        steps[-1]["properties"]["type"] not in ("WALK", "WALKING") or
        walk_m is None or unverified_transfers
    ) else "whole_route")
    return candidate
