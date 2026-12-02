"""Festival metro markers coloured by official surrounding-area population."""

import asyncio
from datetime import datetime, timedelta

from api.errors import ApiError
from api.providers.route_base import KST
from api.services import seoul_crowd
from api.services.festival_lookup import find_festival
from api.services.metro_station_access import load_stations
from api.services.seoul_areas import (
    _lat_lng_scales, _polygon_distance, load_catalog, point_distance_m,
)

RADIUS_M = 1000
AREA_RADIUS_M = 250
# Temporary display-only ambiguity threshold; revisit with station entrance geometry.
AREA_COMPETITION_GAP_M = 25
LEVELS = {"여유", "보통", "약간 붐빔", "붐빔"}


def _nearby(lat: float, lng: float) -> list[dict]:
    stations = []
    for station in load_stations():
        distance = point_distance_m(lat, lng, station["lat"], station["lng"])
        if distance <= RADIUS_M:
            stations.append({**station, "distance_m": round(distance)})
    return sorted(stations, key=lambda item: (item["distance_m"], item["station_id"]))[:12]


def _unknown(station: dict, reason: str, areas: tuple = (), area_distance_m: float | None = None) -> dict:
    return {**station, "crowd": {"status": "unavailable", "level": None, "reason": reason,
            "area_code": areas[0].code if areas else None, "area_name": areas[0].name if areas else None,
            "area_distance_m": round(area_distance_m, 1) if area_distance_m is not None else None,
            "matched_areas": [{"area_code": area.code, "area_name": area.name} for area in areas],
            "areas": [],
            "population_min": None, "population_max": None, "observed_at": None,
            "source": "서울시 실시간 도시데이터"}}


def _map_area(station: dict, catalog_areas: tuple) -> tuple[tuple, float, str | None]:
    """Map a station point to an official polygon for display, never festival approval."""
    lat, lng = station["lat"], station["lng"]
    lat_scale, lng_scale = _lat_lng_scales(lat)
    candidates = []
    for area in catalog_areas:
        if not area.polygons:
            continue
        measured = [_polygon_distance(polygon, lat, lng, lat_scale, lng_scale) for polygon in area.polygons]
        distance = min(value[0] for value in measured)
        depth = max(value[1] for value in measured)
        candidates.append((distance, -depth, area.code, area))
    candidates.sort(key=lambda candidate: candidate[:3])
    if not candidates or candidates[0][0] > AREA_RADIUS_M:
        return (), 0.0, "no_official_area"
    nearest_distance = candidates[0][0]
    # Include close competitors even when they cross the 250 m search boundary.
    competitors = tuple(candidate[3] for candidate in candidates
                        if candidate[0] - nearest_distance <= AREA_COMPETITION_GAP_M)
    return competitors, nearest_distance, "competing_areas" if len(competitors) > 1 else None


def _area_distance(station: dict, area: object) -> float:
    lat, lng = station["lat"], station["lng"]
    lat_scale, lng_scale = _lat_lng_scales(lat)
    return min(_polygon_distance(polygon, lat, lng, lat_scale, lng_scale)[0]
               for polygon in area.polygons)


def _resolved_area(area: object, distance: float, reading: object, now: datetime) -> dict:
    result = {"area_code": area.code, "area_name": area.name,
              "distance_m": round(distance, 1), "within_radius": distance <= AREA_RADIUS_M,
              "status": "unavailable", "reason": None, "level": None,
              "last_success_used": False, "latest_fetch_failed": False,
              "population_min": None, "population_max": None, "observed_at": None}
    if isinstance(reading, BaseException) or reading is None or reading.data is None:
        result["reason"] = "api_unavailable"
        return result
    observed = reading.data.observed_at
    if not isinstance(observed, datetime) or observed.tzinfo is None or observed > now + timedelta(minutes=5):
        result["reason"] = "invalid_observed_at"
    elif reading.status != "ok" or now - observed > seoul_crowd._STALE_AFTER:
        result["reason"] = "stale"
    elif reading.data.congest_level not in LEVELS:
        result["reason"] = "invalid_level"
    else:
        result.update(status="ok", level=reading.data.congest_level,
                      last_success_used=getattr(reading, "last_success_used", False),
                      latest_fetch_failed=getattr(reading, "latest_fetch_failed", False),
                      population_min=reading.data.population_min,
                      population_max=reading.data.population_max, observed_at=observed.isoformat())
    return result


async def list_stations(festival_id: str) -> dict:
    festival = await find_festival(festival_id)
    if festival is None:
        raise ApiError(404, "FESTIVAL_NOT_FOUND", "축제를 찾을 수 없습니다.")
    if festival.region_code != "SEOUL" or festival.lat is None or festival.lng is None:
        return {"status": "unsupported", "is_mock": False, "stations": [], "radius_m": RADIUS_M,
                "source": "서울시 실시간 도시데이터"}
    stations = _nearby(festival.lat, festival.lng)
    catalog = load_catalog()
    mapped = []
    unique_areas = {}
    for station in stations:
        areas, area_distance_m, reason = _map_area(station, catalog.areas)
        if reason == "no_official_area":
            mapped.append(_unknown(station, reason, area_distance_m=area_distance_m))
            continue
        for area in areas:
            unique_areas[area.code] = area
        mapped.append((station, areas, area_distance_m, reason))

    readings = {}
    if unique_areas and seoul_crowd.uses_real_crowd():
        codes = list(unique_areas)
        values = await asyncio.gather(*(seoul_crowd.get_service().get_area(unique_areas[code]) for code in codes),
                                      return_exceptions=True)
        readings = dict(zip(codes, values, strict=True))
    now = datetime.now(KST)
    result = []
    for item in mapped:
        if isinstance(item, dict):
            result.append(item)
            continue
        station, areas, area_distance_m, reason = item
        if not seoul_crowd.uses_real_crowd():
            result.append(_unknown(station, "real_provider_unavailable", areas, area_distance_m))
            continue
        area_results = [_resolved_area(area, area_distance_m if index == 0 else _area_distance(station, area),
                                       readings.get(area.code), now)
                        for index, area in enumerate(areas)]
        if reason == "competing_areas":
            if any(area["status"] == "ok" for area in area_results):
                result.append({**station, "crowd": {"status": "multiple", "level": None,
                               "reason": "competing_areas", "area_code": None, "area_name": None,
                               "area_distance_m": round(area_distance_m, 1),
                               "matched_areas": [{"area_code": area.code, "area_name": area.name} for area in areas],
                               "areas": area_results, "population_min": None, "population_max": None,
                               "last_success_used": any(area["last_success_used"] for area in area_results),
                               "latest_fetch_failed": any(area["latest_fetch_failed"] for area in area_results),
                               "observed_at": None, "source": "서울시 실시간 도시데이터"}})
            else:
                unknown = _unknown(station, "no_valid_area_data", areas, area_distance_m)
                unknown["crowd"]["areas"] = area_results
                result.append(unknown)
            continue
        area_result = area_results[0]
        if area_result["status"] != "ok":
            result.append(_unknown(station, area_result["reason"], areas, area_distance_m))
            continue
        result.append({**station, "crowd": {"status": "ok", "level": area_result["level"],
                       "reason": None, "area_code": areas[0].code, "area_name": areas[0].name,
                       "area_distance_m": round(area_distance_m, 1),
                       "matched_areas": [{"area_code": areas[0].code, "area_name": areas[0].name}],
                       "areas": area_results, "population_min": area_result["population_min"],
                       "last_success_used": area_result["last_success_used"],
                       "latest_fetch_failed": area_result["latest_fetch_failed"],
                       "population_max": area_result["population_max"],
                       "observed_at": area_result["observed_at"], "source": "서울시 실시간 도시데이터"}})
    return {"status": "ok", "is_mock": False, "stations": result, "radius_m": RADIUS_M,
            "source": "서울시 실시간 도시데이터", "unique_area_lookups": len(readings)}
