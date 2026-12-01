import asyncio
import os
import re

import httpx2

from api.providers.transit_arrivals import distance_m
from api.schemas.festival_info import FacilityCategory, FacilityItem

_URL = "https://dapi.kakao.com/v2/local/search/category.json"
_KEYWORD_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"
_CODES = {"food": "FD6", "attraction": "AT4"}
# 공공데이터(DB)에 없는 지역에서만 쓰는 보충 분류. 버스정류장·화장실·응급실·택시는 카카오 분류가 없다.
FALLBACK_CODES = {"subway_station": "SW8", "parking": "PK6", "hospital": "HP8"}
_BUS_STOP_MATCH_RADIUS_M = 60
_BUS_STOP_CONCURRENCY = 4


def _normalized_bus_stop_name(value: str) -> str:
    value = re.sub(r"(?:버스)?정류장|정류소", "", value.casefold())
    return "".join(re.findall(r"[0-9a-z가-힣]", value))


def _same_bus_stop_name(left: str, right: str) -> bool:
    left_name = _normalized_bus_stop_name(left)
    right_name = _normalized_bus_stop_name(right)
    if not left_name or not right_name:
        return False
    if left_name == right_name:
        return True
    # 카카오와 서울시가 지점명 앞뒤의 기관명 등을 조금 다르게 쓰는 경우만 허용한다.
    return min(len(left_name), len(right_name)) >= 4 and (
        left_name in right_name or right_name in left_name
    )


async def align_bus_stops(
    stops: list[FacilityItem],
) -> tuple[list[FacilityItem], int]:
    """카카오 지도 POI와 확실히 일치하는 정류장만 카카오 좌표로 정렬한다."""
    key = os.environ.get("KAKAO_REST_API_KEY")
    if not key or not stops:
        return stops, 0

    semaphore = asyncio.Semaphore(_BUS_STOP_CONCURRENCY)

    async with httpx2.AsyncClient(timeout=2.5) as client:
        async def align(stop: FacilityItem) -> tuple[FacilityItem, bool]:
            try:
                async with semaphore:
                    response = await client.get(
                        _KEYWORD_URL,
                        headers={"Authorization": f"KakaoAK {key}"},
                        params={
                            "query": f"{stop.name} 버스정류장",
                            "x": stop.lng,
                            "y": stop.lat,
                            "radius": _BUS_STOP_MATCH_RADIUS_M,
                            "sort": "distance",
                            "size": 5,
                        },
                    )
                response.raise_for_status()
                documents = response.json().get("documents")
                if not isinstance(documents, list):
                    return stop, False

                matches: list[tuple[float, dict, float, float]] = []
                for document in documents:
                    try:
                        name = str(document["place_name"])
                        category = str(document.get("category_name") or "")
                        lat, lng = float(document["y"]), float(document["x"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if "버스정류장" not in category or not _same_bus_stop_name(stop.name, name):
                        continue
                    offset = distance_m(stop.lat, stop.lng, lat, lng)
                    if offset <= _BUS_STOP_MATCH_RADIUS_M:
                        matches.append((offset, document, lat, lng))

                if not matches:
                    return stop, False
                _, document, lat, lng = min(matches, key=lambda match: match[0])
                extra = dict(stop.extra)
                extra.update({
                    "coordinate_source": "kakao_local",
                    "kakao_place_id": str(document.get("id") or ""),
                })
                return stop.model_copy(update={"lat": lat, "lng": lng, "extra": extra}), True
            except (httpx2.HTTPError, ValueError, TypeError, KeyError):
                return stop, False

        try:
            results = await asyncio.wait_for(
                asyncio.gather(*(align(stop) for stop in stops)),
                timeout=3.5,
            )
        except TimeoutError:
            return stops, 0

    return [item for item, _ in results], sum(matched for _, matched in results)


async def nearby_places(
    category: FacilityCategory, lat: float, lng: float, radius_m: int, limit: int,
) -> list[FacilityItem] | None:
    key = os.environ.get("KAKAO_REST_API_KEY")
    if not key:
        return None
    items: list[FacilityItem] = []
    try:
        async with asyncio.timeout(3.0), httpx2.AsyncClient(timeout=3.0) as client:
            for page in range(1, min(4, (limit + 14) // 15) + 1):
                response = await client.get(_URL, headers={"Authorization": f"KakaoAK {key}"}, params={
                    "category_group_code": _CODES.get(category) or FALLBACK_CODES[category], "x": lng, "y": lat,
                    "radius": radius_m, "sort": "distance", "size": 15, "page": page,
                })
                response.raise_for_status()
                body = response.json()
                documents = body.get("documents")
                if not isinstance(documents, list):
                    return None
                for doc in documents:
                    try:
                        place_lat, place_lng = float(doc["y"]), float(doc["x"])
                        place_id, name = str(doc["id"]), str(doc["place_name"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if not (33 <= place_lat <= 39 and 124 <= place_lng <= 132 and place_id and name):
                        continue
                    distance = round(distance_m(lat, lng, place_lat, place_lng), 1)
                    if distance <= radius_m:
                        items.append(FacilityItem(
                            facility_id=f"kakao:{place_id}", category=category, name=name,
                            lat=place_lat, lng=place_lng, distance_m=distance,
                            address=doc.get("road_address_name") or doc.get("address_name"),
                            source="kakao_local",
                        ))
                if body.get("meta", {}).get("is_end", True):
                    break
    except (TimeoutError, httpx2.HTTPError, ValueError, TypeError, KeyError):
        return None
    items.sort(key=lambda item: (item.distance_m, item.facility_id))
    return items[:limit]
