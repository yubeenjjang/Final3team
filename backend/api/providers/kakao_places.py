import asyncio
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any
from unicodedata import normalize

import httpx2

from api.services.site_metrics import measure_provider

from api.providers.festival_source import MemorySourceCache
from api.providers.quota import QuotaGuard
from api.providers.route_base import private_transport_logs
from api.providers.transit_arrivals import distance_m
from api.schemas.companions import MeetingPlace
from api.schemas.festival_info import FacilityCategory, FacilityItem, SourceError
from api.services.api_call_status import record_result

_URL = "https://dapi.kakao.com/v2/local/search/category.json"
_KEYWORD_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"
_CODES = {"accommodation": "AD5", "attraction": "AT4"}
# 공공데이터(DB)에 없는 지역에서만 쓰는 보충 분류. 버스정류장·화장실·응급실·택시는 카카오 분류가 없다.
FALLBACK_CODES = {"subway_station": "SW8", "parking": "PK6", "hospital": "HP8"}
MATCH_RADII_M = {"bus_stop": 60, "subway_station": 150, "parking": 60, "hospital": 60}
_ALIGNMENT_LIMIT = 5
_ALIGNMENT_TIMEOUT_S = 5.5
_PLACE_CACHE = MemorySourceCache(monotonic)
_PLACE_TTL_S = 600
_RATE_LIMIT_COOLDOWN_S = 60
_rate_limited_until = 0.0
_SEARCH_PAGE_SIZE = 15
_SEARCH_TIMEOUT_S = 3.0
_NEAR_M, _MIDDLE_M = 300, 700
_METERS_PER_LAT_DEGREE = 111_195
_BAND_SLOTS = (0, 1, 2, 0, 1, 2, 0, 1, 2, 0)
_BUILDING_ADDRESS = re.compile(
    r"^(.+?(?:대로|로|길))\s+((?:지하\s+)?[0-9]+(?:\s*-\s*[0-9]+)?)(?=$|[\s,(])"
)


class PlaceLookupError(ValueError):
    def __init__(self, error: SourceError, items: list[FacilityItem] | None = None) -> None:
        super().__init__(error.message)
        self.error = error
        self.items = items or []


def _quota_error(*, upstream: bool = False) -> PlaceLookupError:
    message = "카카오 장소 요청이 일시적으로 제한됐어요." if upstream else "카카오 장소 조회 한도를 다 썼어요."
    return PlaceLookupError(SourceError(
        code="SOURCE_RETRY_DELAYED", message=message, retryable=upstream,
    ))


def _source_error(*, http: bool = False) -> PlaceLookupError:
    return PlaceLookupError(SourceError(
        code="SOURCE_HTTP_ERROR" if http else "SOURCE_RESULT_ERROR",
        message="카카오 장소를 조회할 수 없어요.", retryable=True,
    ))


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
    global _rate_limited_until
    if monotonic() < _rate_limited_until:
        raise _quota_error(upstream=True)
    if not await asyncio.to_thread(quota.try_acquire, "kakao_local"):
        raise _quota_error()
    try:
        with private_transport_logs():
            with measure_provider("kakao_places"):
                response = await client.get(url, headers={"Authorization": f"KakaoAK {key}"}, params=params)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("documents"), list):
            raise ValueError("카카오 장소 결과 형식이 올바르지 않아요.")
    except (httpx2.HTTPError, OSError, ValueError) as exc:
        rate_limited = isinstance(exc, httpx2.HTTPStatusError) and exc.response.status_code == 429
        error = _quota_error(upstream=True) if rate_limited else _source_error(http=isinstance(exc, httpx2.HTTPError))
        if rate_limited:
            _rate_limited_until = monotonic() + _RATE_LIMIT_COOLDOWN_S
        await record_result(
            "kakao_places", "failed",
            error_code=error.error.code, error_summary=error.error.message,
            cooldown_until=datetime.now(timezone.utc) + timedelta(seconds=_RATE_LIMIT_COOLDOWN_S) if rate_limited else None,
        )
        raise error from None
    await record_result("kakao_places", "success")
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
    candidates = sorted(
        (item for item in items if item.category in MATCH_RADII_M),
        key=lambda item: (item.distance_m, item.facility_id),
    )[:_ALIGNMENT_LIMIT]
    if not key or not candidates:
        return items
    try:
        quota = QuotaGuard()
    except ValueError:
        return items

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
        async def load_match() -> tuple[float, float, str] | None:
            async with httpx2.AsyncClient(timeout=2.5, trust_env=False) as client:
                documents, _ = await _search(client, _KEYWORD_URL, key, quota, params)
            match = _nearest_match(item, documents, radius_m)
            if match is item:
                return None
            return match.lat, match.lng, match.extra["kakao_place_id"]

        try:
            match = await _PLACE_CACHE.cached(
                "kakao_alignment", repr((item.category, params)), _PLACE_TTL_S, load_match,
            )
        except (httpx2.HTTPError, OSError, ValueError, TypeError, KeyError):
            return item
        if match is None:
            return item
        lat, lng, place_id = match
        return item.model_copy(update={
            "lat": lat, "lng": lng,
            "extra": {**item.extra, "coordinate_source": "kakao_local", "kakao_place_id": place_id},
        })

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


def _place_candidates(
    documents: list[Any], category: FacilityCategory, lat: float, lng: float, radius_m: int,
) -> list[tuple[FacilityItem, str | None]]:
    candidates = []
    for doc in documents:
        try:
            place_lat, place_lng = float(doc["y"]), float(doc["x"])
            place_id, name = doc["id"], doc["place_name"]
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not (33 <= place_lat <= 39 and 124 <= place_lng <= 132):
            continue
        if not (isinstance(place_id, str) and place_id and isinstance(name, str) and name):
            continue
        distance = distance_m(lat, lng, place_lat, place_lng)
        if distance > radius_m:
            continue
        road = doc.get("road_address_name")
        building = None
        if isinstance(road, str):
            normalized_road = " ".join(normalize("NFKC", road).casefold().split())
            if match := _BUILDING_ADDRESS.match(normalized_road):
                building = f"{match[1]} {match[2].replace(' ', '')}"
        candidates.append((FacilityItem(
            facility_id=f"kakao:{place_id}", category=category, name=name,
            lat=place_lat, lng=place_lng, distance_m=distance,
            address=road or doc.get("address_name"), source="kakao_local",
        ), building))
    return candidates


def _place_order(item: FacilityItem) -> tuple[float, str]:
    return item.distance_m, item.facility_id


def _distribute_places(
    candidates: list[tuple[FacilityItem, str | None]], limit: int,
) -> tuple[list[FacilityItem], bool]:
    seen_ids, seen_buildings = set(), set()
    unique: list[FacilityItem] = []
    for item, building in sorted(candidates, key=lambda candidate: _place_order(candidate[0])):
        if item.facility_id in seen_ids or building in seen_buildings:
            continue
        seen_ids.add(item.facility_id)
        if building:
            seen_buildings.add(building)
        if any(distance_m(item.lat, item.lng, other.lat, other.lng) <= 25 for other in unique):
            continue
        unique.append(item)

    bands: list[list[FacilityItem]] = [[], [], []]
    for item in unique:
        band = int(item.distance_m > _NEAR_M) + int(item.distance_m > _MIDDLE_M)
        bands[band].append(item)
    slots = Counter(_BAND_SLOTS[index % len(_BAND_SLOTS)] for index in range(limit))
    reserved = {item.facility_id for index, band in enumerate(bands) for item in band[:slots[index]]}
    remaining = limit - len(reserved)
    for item in unique:
        if remaining == 0:
            break
        if item.facility_id not in reserved:
            reserved.add(item.facility_id)
            remaining -= 1
    selected = [item for item in unique if item.facility_id in reserved]
    needs_more = any(len(band) < slots[index] for index, band in enumerate(bands))
    return selected, needs_more


async def _search_diverse_places(
    category: FacilityCategory, lat: float, lng: float, radius_m: int, limit: int, key: str,
) -> list[FacilityItem]:
    quota = QuotaGuard()
    deadline = asyncio.get_running_loop().time() + _SEARCH_TIMEOUT_S
    near_radius = min(radius_m, _NEAR_M)
    queries = [(lat, near_radius)]
    # 카카오는 중심과 반경으로 검색한다. 바깥 구간은 각각 중심을 옮겨
    # 축제장 바로 앞의 가게가 양쪽 구간의 첫 페이지까지 채우지 않게 한다.
    for lower, upper, direction in ((_NEAR_M, _MIDDLE_M, 1), (_MIDDLE_M, radius_m, -1)):
        upper = min(upper, radius_m)
        if upper > lower:
            offset = (lower + upper) / 2 * direction / _METERS_PER_LAT_DEGREE
            queries.append((lat + offset, (upper - lower + 1) // 2))

    async with httpx2.AsyncClient(timeout=_SEARCH_TIMEOUT_S, trust_env=False) as client:
        errors: list[PlaceLookupError] = []

        async def fetch(center: float, radius: int, page: int = 1) -> tuple[list[Any], bool] | None:
            try:
                async with asyncio.timeout_at(deadline):
                    documents, body = await _search(client, _URL, key, quota, {
                        "category_group_code": _CODES[category], "x": lng, "y": center,
                        "radius": radius, "sort": "distance", "size": _SEARCH_PAGE_SIZE, "page": page,
                    })
                meta = body.get("meta")
                return documents, isinstance(meta, dict) and meta.get("is_end") is False
            except PlaceLookupError as exc:
                errors.append(exc)
                return None
            except (TimeoutError, httpx2.HTTPError, OSError, ValueError, TypeError, KeyError):
                errors.append(_source_error())
                return None

        pages = await asyncio.gather(*(fetch(center, radius) for center, radius in queries))
        candidates = [
            candidate
            for result in pages if result is not None
            for candidate in _place_candidates(result[0], category, lat, lng, radius_m)
        ]
        selected, needs_more = _distribute_places(candidates, limit)
        near_documents, has_next = pages[0] or ([], False)
        use_extra_page = needs_more if radius_m > near_radius else has_next and len(selected) < limit
        if use_extra_page:
            page = 2 if has_next or len(near_documents) == _SEARCH_PAGE_SIZE else 1
            extra = await fetch(lat, radius_m, page)
            pages.append(extra)
            if extra is not None:
                candidates.extend(_place_candidates(extra[0], category, lat, lng, radius_m))
                selected, _ = _distribute_places(candidates, limit)

    if errors:
        error = next((error for error in errors if error.error.code == "SOURCE_RETRY_DELAYED"), errors[0])
        raise PlaceLookupError(error.error, selected)
    return selected


async def _search_fallback_places(
    category: FacilityCategory, lat: float, lng: float, radius_m: int, limit: int, key: str,
) -> list[FacilityItem]:
    items: list[FacilityItem] = []
    quota = QuotaGuard()
    async with asyncio.timeout(_SEARCH_TIMEOUT_S), httpx2.AsyncClient(timeout=_SEARCH_TIMEOUT_S, trust_env=False) as client:
        for page in range(1, min(4, (limit + _SEARCH_PAGE_SIZE - 1) // _SEARCH_PAGE_SIZE) + 1):
            documents, body = await _search(client, _URL, key, quota, {
                "category_group_code": FALLBACK_CODES[category], "x": lng, "y": lat,
                "radius": radius_m, "sort": "distance", "size": _SEARCH_PAGE_SIZE, "page": page,
            })
            items.extend(item for item, _ in _place_candidates(documents, category, lat, lng, radius_m))
            meta = body.get("meta")
            if not isinstance(meta, dict) or meta.get("is_end") is not False:
                break
    return sorted(items, key=_place_order)[:limit]


async def nearby_places(
    category: FacilityCategory, lat: float, lng: float, radius_m: int, limit: int,
    *, festival_id: str | None = None,
) -> list[FacilityItem]:
    key = os.environ.get("KAKAO_REST_API_KEY", "").strip()
    if not key:
        raise PlaceLookupError(SourceError(
            code="SOURCE_NOT_CONFIGURED", message="카카오 장소 검색을 사용할 수 없어요.", retryable=False,
        ))
    try:
        search = _search_diverse_places if category in _CODES else _search_fallback_places
        target = repr((festival_id, category, lat, lng, radius_m, limit))
        items = await _PLACE_CACHE.cached(
            "kakao_local", target, _PLACE_TTL_S, lambda: search(category, lat, lng, radius_m, limit, key),
        )
    except PlaceLookupError as exc:
        if not exc.items:
            raise
        raise PlaceLookupError(exc.error, [
            item.model_copy(update={"distance_m": round(item.distance_m, 1)}) for item in exc.items
        ]) from None
    except (TimeoutError, httpx2.HTTPError, OSError, ValueError, TypeError, KeyError):
        raise _source_error() from None
    return [item.model_copy(deep=True, update={"distance_m": round(item.distance_m, 1)}) for item in items]

async def search_meeting_places(query: str) -> list[MeetingPlace]:
    """Look up public meeting place candidates using the existing Kakao quota."""
    key = os.environ.get("KAKAO_REST_API_KEY", "").strip()
    if not key:
        raise ValueError("카카오 장소 검색을 사용할 수 없어요.")
    async with httpx2.AsyncClient(timeout=_SEARCH_TIMEOUT_S, trust_env=False) as client:
        documents, _ = await _search(
            client, _KEYWORD_URL, key, QuotaGuard(), {"query": query, "size": 8},
        )
    places = []
    for doc in documents:
        if not isinstance(doc, dict) or not str(doc.get("place_name") or "").strip():
            continue
        try:
            places.append(MeetingPlace(
                name=doc["place_name"],
                address=doc.get("road_address_name") or doc.get("address_name") or None,
                lat=float(doc["y"]), lng=float(doc["x"]),
            ))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return places
