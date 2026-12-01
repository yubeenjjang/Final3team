"""Festival crowd map data. The response keeps unavailable layers explicit."""

import asyncio
from math import isfinite

from api.errors import ApiError
from api.services import facilities, seoul_crowd, seoul_road_traffic
from api.services.festival_lookup import find_festival
from api.services.seoul_areas import classify_areas, load_catalog
from api.services.seoul_crowd_mapping import approved_area_codes, needs_human_review


def _geometry(area) -> dict[str, object]:
    # Internal catalog points are (lat, lng); GeoJSON requires (lng, lat).
    polygons = [[[[lng, lat] for lat, lng in ring] for ring in polygon] for polygon in area.polygons]
    return {"type": "Polygon", "coordinates": polygons[0]} if len(polygons) == 1 else {
        "type": "MultiPolygon", "coordinates": polygons,
    }


async def get_crowd_map(festival_id: str) -> dict[str, object]:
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
    if seoul_crowd.uses_real_crowd():
        codes = approved_area_codes(festival)
        if not needs_human_review(festival):
            codes.update(area.code for area in classify_areas(lat, lng, catalog.areas).auto_areas)
        selected = [area for area in catalog.areas if area.code in codes]
        if selected:
            service = seoul_crowd.get_service()
            road_enabled = seoul_road_traffic.uses_real_roads()
            population_task = asyncio.gather(*(service.get_area(area) for area in selected))
            road_task = (asyncio.gather(*(seoul_road_traffic.get_service().get_area(area.code) for area in selected))
                         if road_enabled else None)
            population_readings = await population_task
            features = []
            for area, reading in zip(selected, population_readings, strict=True):
                properties = {
                    "area_code": area.code, "area_name": area.name, "status": reading.status,
                    "source": "seoul_citydata", "observed_at": None,
                    "congest_level": None, "population_min": None, "population_max": None,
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
            }
            if road_task is not None:
                road_readings = await road_task
                road_features: dict[str, dict[str, object]] = {}
                for reading in road_readings:
                    for feature in reading["features"]:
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
                    "source": "seoul_citydata", "scope": "approved_areas_only",
                    "notice": "차량 도로 소통이며 관측 구역 주변 링크만 표시합니다. 시각은 도로 섹션 기준입니다.",
                }
            else:
                layers["road_traffic"]["reason"] = "road_provider_not_real"
        else:
            layers["population"] = {"status": "unavailable", "features": [], "reason": "no_approved_mapping"}
    else:
        layers["population"] = {"status": "unavailable", "features": [], "reason": "crowd_provider_not_real"}
        layers["road_traffic"] = {"status": "unavailable", "features": [], "reason": "crowd_provider_not_real"}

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
