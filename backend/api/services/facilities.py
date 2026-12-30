import asyncio
import os

from sqlalchemy.exc import SQLAlchemyError

from api.errors import ApiError
from api.providers import kakao_places
from api.providers.transit_arrivals import distance_m
from api.repositories.festival_info import nearby_facility_items
from api.schemas.festival_info import (
    Coverage, FacilitiesResponse, FacilityCategory, InfoStatus, SourceError,
)
from api.services.festival_lookup import find_festival

DEFAULT_CATEGORIES: tuple[FacilityCategory, ...] = (
    "toilet", "parking", "hospital", "emergency", "subway_station", "bus_stop",
    "bike_zone", "taxi_stand", "accommodation", "attraction",
)
_ALL_CATEGORIES = set(DEFAULT_CATEGORIES) | {"locker", "pharmacy"}
_DB_CATEGORIES = set(DEFAULT_CATEGORIES) - {"accommodation", "attraction"}


def parse_categories(value: str | None) -> list[FacilityCategory]:
    if value is None:
        return list(DEFAULT_CATEGORIES)
    categories = [part.strip() for part in value.split(",")]
    if not categories or any(not part or part not in _ALL_CATEGORIES for part in categories):
        raise ApiError(422, "INVALID_CATEGORIES", "시설 분류를 확인해 주세요.")
    return list(dict.fromkeys(categories))  # type: ignore[return-value]


async def get_facilities(
    festival_id: str, categories: list[FacilityCategory], radius_m: int, limit_per_category: int,
) -> FacilitiesResponse:
    festival = await find_festival(festival_id)
    if festival is None:
        raise ApiError(404, "FESTIVAL_NOT_FOUND", "축제를 찾을 수 없습니다.")
    real = os.environ.get("FACILITIES_PROVIDER", "mock") == "real"
    response = FacilitiesResponse(
        festival_id=festival_id, is_mock=not real, source="facilities_db" if real else "mock",
        coverage=Coverage(scope="national", region_code=festival.region_code, supported=True),
    )
    if festival.lat is None or festival.lng is None or not (33 <= festival.lat <= 39 and 124 <= festival.lng <= 132):
        response.status = "unavailable"
        response.error = SourceError(code="FESTIVAL_LOCATION_UNKNOWN", message="축제 위치를 확인할 수 없어요.", retryable=False)
        return response
    response.categories_status = {
        category: "unsupported" if category in {"locker", "pharmacy"} else "unverified"
        for category in categories
    }
    db_categories = [category for category in categories if category in _DB_CATEGORIES]
    kakao_used = False
    if not real:
        response.notices.append("시설 위치 DB 조회가 비활성화되어 있어요.")
        response.status = "unverified"
        return response

    async def lookup_places(category: FacilityCategory):
        try:
            return await kakao_places.nearby_places(
                category, festival.lat, festival.lng, radius_m, limit_per_category, festival_id=festival_id,
            )
        except kakao_places.PlaceLookupError as exc:
            return exc

    async def load_places(place_categories: list[FacilityCategory]) -> None:
        results = await asyncio.gather(*(lookup_places(category) for category in place_categories))
        for category, result in zip(place_categories, results, strict=True):
            if isinstance(result, kakao_places.PlaceLookupError):
                response.categories_status[category] = "unavailable"
                if response.error is None or result.error.code == "SOURCE_RETRY_DELAYED":
                    response.error = result.error
                response.items.extend(result.items)
            else:
                response.categories_status[category] = "ok"
                response.items.extend(result)

    if db_categories:
        try:
            rows = await nearby_facility_items(festival.lat, festival.lng, radius_m, db_categories)
        except (SQLAlchemyError, RuntimeError, ValueError):
            for category in db_categories:
                response.categories_status[category] = "unavailable"
            response.status = "unavailable"
            response.error = SourceError(code="SOURCE_RESULT_ERROR", message="시설 위치를 조회할 수 없어요.", retryable=True)
            return response
        grouped = {category: [] for category in db_categories}
        for row in rows:
            if row.category not in grouped or not (33 <= row.lat <= 39 and 124 <= row.lng <= 132):
                continue
            row.distance_m = round(distance_m(festival.lat, festival.lng, row.lat, row.lng), 1)
            if row.distance_m <= radius_m:
                grouped[row.category].append(row)
        selected = []
        for items in grouped.values():
            items.sort(key=lambda item: (item.distance_m, item.facility_id))
            selected.extend(items[:limit_per_category])
            items.clear()
        aligned = await kakao_places.align_facilities(selected)
        for original, item in zip(selected, aligned, strict=True):
            if item is not original:
                distance = distance_m(festival.lat, festival.lng, item.lat, item.lng)
                if distance <= radius_m:
                    item.distance_m = round(distance, 1)
                    kakao_used = True
                else:
                    item = original
            grouped[item.category].append(item)
        for category, items in grouped.items():
            items.sort(key=lambda item: (item.distance_m, item.facility_id))
            response.items.extend(items)
            response.categories_status[category] = "ok" if items else "unverified"
        # 시설 DB(서울 공공데이터)가 비어 있는 지역은 지하철역·주차장·병원만 카카오로 보충한다.
        fallback_categories = [
            category for category, items in grouped.items()
            if not items and category in kakao_places.FALLBACK_CODES
        ]
        await load_places(fallback_categories)
    else:
        fallback_categories = []
    place_categories = [category for category in categories if category in ("accommodation", "attraction")]
    places_start = len(response.items)
    await load_places(place_categories)
    response.items[places_start:] = sorted(
        response.items[places_start:], key=lambda item: (item.distance_m, item.facility_id),
    )
    if any(status == "unavailable" for status in response.categories_status.values()):
        response.status = "unavailable"
    elif all(status == "unsupported" for status in response.categories_status.values()):
        response.status = "unsupported"
    elif not response.items and "ok" not in response.categories_status.values():
        response.status = "unverified"
    if place_categories or fallback_categories or kakao_used:
        response.notices.append("카카오 장소 결과는 최대 10분간 재사용하며, 이후 조회 결과는 달라질 수 있어요.")
    return response
