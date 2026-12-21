"""Festival crowd map data. The response keeps unavailable layers explicit."""

import asyncio
from math import isfinite

from api.errors import ApiError
from api.services import facilities, seoul_crowd, seoul_road_traffic
from api.services.festival_lookup import find_festival
from api.services.seoul_areas import classify_areas, load_catalog
from api.services.seoul_crowd_mapping import approved_area_codes, needs_human_review


RoadViewport = tuple[float, float, float, float]  # south, west, north, east
_MAX_VIEWPORT_SPAN = 0.15
_MAX_VIEWPORT_AREAS = 12


def _overlaps_viewport(points, viewport: RoadViewport) -> bool:
    coords = list(points)
    if not coords:
        return False
    lats, lngs = zip(*coords, strict=True)
    south, west, north, east = viewport
    return min(lats) <= north and max(lats) >= south and min(lngs) <= east and max(lngs) >= west


def _geometry(area) -> dict[str, object]:
    # Internal catalog points are (lat, lng); GeoJSON requires (lng, lat).
    polygons = [[[[lng, lat] for lat, lng in ring] for ring in polygon] for polygon in area.polygons]
    return {"type": "Polygon", "coordinates": polygons[0]} if len(polygons) == 1 else {
        "type": "MultiPolygon", "coordinates": polygons,
    }


async def get_crowd_map(festival_id: str, *, include_population: bool = True,
                        include_roads: bool = True, include_metro_access: bool = True,
                        road_viewport: RoadViewport | None = None) -> dict[str, object]:
    festival = await find_festival(festival_id)
    if festival is None:
        raise ApiError(404, "FESTIVAL_NOT_FOUND", "축제를 찾을 수 없습니다.")
    catalog = load_catalog()
    layers: dict[str, object] = {
        "population": {"status": "unsupported", "features": []},
        "road_traffic": {"status": "unavailable", "features": [], "reason": "no_approved_mapping"},
        "metro_access": {"status": "unavailable", "features": [], "reason": "facility_positions_unavailable"},
    }
    result: dict[str, object] = {
        "festival_id": festival_id, "is_mock": False,
        "coverage": {"scope": "seoul_only", "region_code": festival.region_code,
                     "supported": festival.region_code == "SEOUL"},
        "source_url": catalog.source_url, "layers": layers,
    }
    if festival.region_code != "SEOUL":
        layers["population"] = {"status": "unsupported", "features": [], "reason": "outside_seoul"}
        layers["road_traffic"] = {"status": "unsupported", "features": [], "reason": "outside_seoul"}
        layers["metro_access"] = {"status": "unsupported", "features": [], "reason": "outside_seoul"}
        return result
    lat, lng = festival.lat, festival.lng
    if lat is None or lng is None or not (isfinite(lat) and isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
        layers["population"] = {"status": "unavailable", "features": [], "reason": "missing_coordinates"}
        layers["road_traffic"] = {"status": "unavailable", "features": [], "reason": "missing_coordinates"}
        return result

    result["center"] = {"lat": lat, "lng": lng}
    if include_population or include_roads:
        codes = approved_area_codes(festival)
        if not needs_human_review(festival):
            codes.update(area.code for area in classify_areas(lat, lng, catalog.areas).auto_areas)
        selected = [area for area in catalog.areas if area.code in codes]
        road_areas = selected
        if include_roads and road_viewport is not None:
            south, west, north, east = road_viewport
            road_areas = []
            reason = "viewport_no_coverage"
            if max(north - south, east - west) > _MAX_VIEWPORT_SPAN:
                reason = "viewport_too_wide"
            else:
                road_areas = [
                    area for area in catalog.areas
                    if _overlaps_viewport(
                        (point for polygon in area.polygons for ring in polygon for point in ring),
                        road_viewport,
                    )
                ]
                if len(road_areas) > _MAX_VIEWPORT_AREAS:
                    road_areas = []
                    reason = "viewport_too_wide"
            if not road_areas:
                layers["road_traffic"]["reason"] = reason

        if selected or road_areas:
            population_enabled = bool(selected) and include_population and seoul_crowd.uses_real_crowd()
            road_enabled = bool(road_areas) and include_roads and seoul_road_traffic.uses_real_roads()
            population_task = (asyncio.gather(*(seoul_crowd.get_service().get_area(area) for area in selected))
                               if population_enabled else None)
            road_task = (asyncio.gather(*(seoul_road_traffic.get_service().get_area(area.code) for area in road_areas))
                         if road_enabled else None)
            if population_task is not None:
                population_readings = await population_task
                features = []
                for area, reading in zip(selected, population_readings, strict=True):
                    properties = {
                        "area_code": area.code, "area_name": area.name, "status": reading.status,
                        "source": "seoul_citydata", "observed_at": None,
                        "congest_level": None, "population_min": None, "population_max": None,
                        "last_success_used": getattr(reading, "last_success_used", False),
                        "latest_fetch_failed": getattr(reading, "latest_fetch_failed", False),
                    }
                    if reading.data is not None:
                        properties.update({
                            "observed_at": reading.data.observed_at.isoformat(),
                            "congest_level": reading.data.congest_level,
                            "population_min": reading.data.population_min,
                            "population_max": reading.data.population_max,
                        })
                    features.append({"type": "Feature", "geometry": _geometry(area), "properties": properties})
                layers["population"] = {
                    "status": "ok" if any(f["properties"]["status"] == "ok" for f in features) else
                              "stale" if any(f["properties"]["status"] == "stale" for f in features) else "unavailable",
                    "features": features,
                    "last_success_used": any(getattr(r, "last_success_used", False) for r in population_readings),
                    "latest_fetch_failed": any(getattr(r, "latest_fetch_failed", False) for r in population_readings),
                }
            elif include_population and selected:
                layers["population"] = {"status": "unavailable", "features": [], "reason": "crowd_provider_not_real"}
            if road_task is not None:
                road_readings = await road_task
                road_features: dict[str, dict[str, object]] = {}
                for reading in road_readings:
                    for feature in reading["features"]:
                        if road_viewport is not None and not _overlaps_viewport(
                            ((lat, lng) for lng, lat in feature["geometry"]["coordinates"]), road_viewport,
                        ):
                            continue
                        props = feature["properties"]
                        key = props["link_id"]
                        previous = road_features.get(key)
                        if previous is None or props["observed_at"] > previous["properties"]["observed_at"]:
                            road_features[key] = feature
                road_status = ("ok" if any(r["status"] == "ok" for r in road_readings) else
                               "stale" if any(r["status"] == "stale" for r in road_readings) else "unavailable")
                layers["road_traffic"] = {
                    "status": road_status,
                    "features": list(road_features.values()),
                    "last_success_used": any(r.get("last_success_used", False) for r in road_readings),
                    "latest_fetch_failed": any(r.get("latest_fetch_failed", False) for r in road_readings),
                    "source": "seoul_citydata", "scope": "viewport" if road_viewport is not None else "approved_areas_only",
                    "notice": "차량 도로 소통이며 관측 구역 주변 링크만 표시합니다. 시각은 도로 섹션 기준입니다.",
                }
            elif include_roads and road_areas:
                layers["road_traffic"]["reason"] = "road_provider_not_real"
        else:
            if include_population:
                layers["population"] = {"status": "unavailable", "features": [], "reason": "no_approved_mapping"}
    if not include_population:
        layers["population"] = {"status": "unavailable", "features": [], "reason": "layer_disabled"}
    if not include_roads:
        layers["road_traffic"] = {"status": "unavailable", "features": [], "reason": "layer_disabled"}

    if not include_metro_access:
        return result
    try:
        facility_result = await facilities.get_facilities(festival_id, ["subway_station"], 500, 50)
    except Exception:
        return result
    if facility_result.categories_status.get("subway_station") == "ok":
        features = []
        for item in facility_result.items:
            station_areas = classify_areas(item.lat, item.lng, catalog.areas).auto_areas
            features.append({
                "type": "Feature", "geometry": {"type": "Point", "coordinates": [item.lng, item.lat]},
                "properties": {"station_id": item.ref_code or item.facility_id, "name": item.name,
                               "distance_m": item.distance_m, "status": "ok", "crowd_scope": "outside_access_only",
                               "observed_at": None, "congest_level": None,
                               "containing_area_codes": [area.code for area in station_areas]},
            })
        layers["metro_access"] = {"status": "ok", "features": features,
                                   "notice": "역 위치 정보이며 역 내부 또는 열차 혼잡도가 아닙니다."}
    return result
