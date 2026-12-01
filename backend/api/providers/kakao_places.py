import asyncio
import os
import re
from collections import Counter
from typing import Any
from unicodedata import normalize

import httpx2

from api.providers.quota import QuotaGuard
from api.providers.route_base import private_transport_logs
from api.providers.transit_arrivals import distance_m
from api.schemas.festival_info import FacilityCategory, FacilityItem

_URL = "https://dapi.kakao.com/v2/local/search/category.json"
_KEYWORD_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"
_CODES = {"convenience_store": "CS2", "attraction": "AT4"}
# 공공데이터(DB)에 없는 지역에서만 쓰는 보충 분류. 버스정류장·화장실·응급실·택시는 카카오 분류가 없다.
FALLBACK_CODES = {"subway_station": "SW8", "parking": "PK6", "hospital": "HP8"}
MATCH_RADII_M = {"bus_stop": 60, "subway_station": 150, "parking": 60, "hospital": 60}
# 지도에서 "전체"를 선택하면 분류별 시설이 한 번에 들어온다. 동시 요청 수가
# 너무 작으면 앞쪽 시설만 보정되고 뒤쪽 정류장·주차장은 전체 제한 시간에 걸려
# 공공데이터 좌표로 남는다. 카카오 Local API의 짧은 조회를 적당히 병렬화한다.
_ALIGNMENT_CONCURRENCY = 12
_ALIGNMENT_TIMEOUT_S = 5.5


def _name_key(category: FacilityCategory, value: str) -> str:
    value = normalize("NFKC", value).casefold().strip()
    if category == "bus_stop":
        value = re.sub(r"(?:버스\s*)?정류[장소]$", "", value)
    elif category == "subway_station":
        # 카카오 역명에는 부역명과 노선명이 붙을 수 있다. 출구 이름은 그대로 비교한다.
        if "출구" not in value and "출입구" not in value:
            value = re.sub(r"\([^)]*\)", "", value)
            value = re.sub(r"(?<=역)\s+[0-9a-z가-힣]+선$", "", value.strip())
    return "".join(char for char in value if char.isalnum())


async def _search(
    client: httpx2.AsyncClient, url: str, key: str, quota: QuotaGuard, params: dict[str, str | int | float],
) -> tuple[list[Any], dict[str, Any]]:
    if not await asyncio.to_thread(quota.try_acquire, "kakao_local"):
        raise ValueError("카카오 장소 일일 조회 한도를 사용했어요.")
    with private_transport_logs():
        response = await client.get(url, headers={"Authorization": f"KakaoAK {key}"}, params=params)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or not isinstance(body.get("documents"), list):
        raise ValueError("카카오 장소 결과 형식이 올바르지 않아요.")
    return body["documents"], body


def _nearest_match(item: FacilityItem, documents: list[Any], radius_m: int) -> FacilityItem:
    expected_name = _name_key(item.category, item.name)
    category_code = FALLBACK_CODES.get(item.category)
    best: tuple[float, float, str] | None = None
    best_offset = float("inf")
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        name, place_id = doc.get("place_name"), doc.get("id")
        if not (isinstance(name, str) and isinstance(place_id, str) and place_id):
            continue
        if not expected_name or _name_key(item.category, name) != expected_name:
            continue
        if category_code:
            if doc.get("category_group_code") != category_code:
                continue
        elif "버스정류장" not in str(doc.get("category_name") or ""):
            continue
        try:
            lat, lng = float(doc["y"]), float(doc["x"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not (33 <= lat <= 39 and 124 <= lng <= 132):
            continue
        offset = distance_m(item.lat, item.lng, lat, lng)
        if offset <= radius_m and offset < best_offset:
            best_offset = offset
            best = (lat, lng, place_id)
    if best is None:
        return item
    lat, lng, place_id = best
    extra = {**item.extra, "coordinate_source": "kakao_local", "kakao_place_id": place_id}
    return item.model_copy(update={"lat": lat, "lng": lng, "extra": extra})


async def align_facilities(items: list[FacilityItem]) -> list[FacilityItem]:
    """가까운 동일 장소의 카카오 좌표만 응답에 사용한다."""
    key = os.environ.get("KAKAO_REST_API_KEY", "").strip()
    candidates = [item for item in items if item.category in MATCH_RADII_M]
    if not key or not candidates:
        return items
    try:
        quota = QuotaGuard()
    except ValueError:
        return items

    semaphore = asyncio.Semaphore(_ALIGNMENT_CONCURRENCY)
    async with httpx2.AsyncClient(timeout=2.5, trust_env=False) as client:
        async def align(item: FacilityItem) -> FacilityItem:
            radius_m = MATCH_RADII_M[item.category]
            params: dict[str, str | int | float] = {
                "query": item.name, "x": item.lng, "y": item.lat,
                "radius": radius_m, "sort": "distance", "size": 5,
            }
            if item.category == "bus_stop":
                params["query"] = f"{item.name} 버스정류장"
            else:
                params["category_group_code"] = FALLBACK_CODES[item.category]
            try:
                async with semaphore:
                    documents, _ = await _search(client, _KEYWORD_URL, key, quota, params)
                return _nearest_match(item, documents, radius_m)
            except (httpx2.HTTPError, OSError, ValueError, TypeError, KeyError):
                return item

        tasks = [asyncio.create_task(align(item)) for item in candidates]
        try:
            async with asyncio.timeout(_ALIGNMENT_TIMEOUT_S):
                await asyncio.gather(*tasks)
        except TimeoutError:
            pass  # 제한 시간 안에 끝난 보정 좌표는 응답에 사용한다.

    matches = {}
    for original, task in zip(candidates, tasks, strict=True):
        if not task.cancelled() and (matched := task.result()) is not original:
            matches[original.facility_id] = matched
    # 서로 다른 승차 지점이 같은 카카오 정류장에 대응하면 어느 쪽인지 특정할 수 없다.
    bus_place_counts = Counter(
        item.extra["kakao_place_id"] for item in matches.values() if item.category == "bus_stop"
    )
    for facility_id, item in list(matches.items()):
        if item.category == "bus_stop" and bus_place_counts[item.extra["kakao_place_id"]] > 1:
            del matches[facility_id]
    return [matches.get(item.facility_id, item) for item in items]


async def nearby_places(
    category: FacilityCategory, lat: float, lng: float, radius_m: int, limit: int,
) -> list[FacilityItem] | None:
    key = os.environ.get("KAKAO_REST_API_KEY", "").strip()
    if not key:
        return None
    items: list[FacilityItem] = []
    try:
        quota = QuotaGuard()
        async with asyncio.timeout(3.0), httpx2.AsyncClient(timeout=3.0, trust_env=False) as client:
            for page in range(1, min(4, (limit + 14) // 15) + 1):
                documents, body = await _search(client, _URL, key, quota, {
                    "category_group_code": _CODES.get(category) or FALLBACK_CODES[category], "x": lng, "y": lat,
                    "radius": radius_m, "sort": "distance", "size": 15, "page": page,
                })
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
    except (TimeoutError, httpx2.HTTPError, OSError, ValueError, TypeError, KeyError):
        return None
    items.sort(key=lambda item: (item.distance_m, item.facility_id))
    return items[:limit]
