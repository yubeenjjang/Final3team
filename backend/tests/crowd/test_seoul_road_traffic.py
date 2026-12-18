import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from api.providers.route_base import KST
from api.providers.seoul_road_traffic import RoadLink, RoadReading, parse_road_response
from api.services import crowd_map
from api.services.seoul_road_traffic import SeoulRoadService
from api.services.seoul_areas import SeoulArea

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "backend/tests/crowd/fixtures/citydata_POI033.txt"
AREA = SeoulArea("POI033", "서울역", [[[(37.55, 126.97), (37.55, 126.98),
                                        (37.56, 126.98), (37.55, 126.97)]]])


def test_preserved_citydata_road_links_have_geojson_lines_and_section_time():
    reading = parse_road_response(SAMPLE.read_bytes(), "POI033")
    assert len(reading.links) == 43
    assert reading.observed_at == datetime(2026, 11, 29, 23, 50, tzinfo=KST)
    assert reading.links[0].link_id == "1010002606"
    assert reading.links[0].level == "서행"
    assert reading.links[0].coordinates[0] == [126.97452224232059, 37.55666447548302]


def test_invalid_road_geometry_is_not_published():
    body = SAMPLE.read_bytes().replace(b"126.9745222423205888_37.5566644754830179", b"999.9745222423205888_37.5566644754830179")
    try:
        parse_road_response(body, "POI033")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid geometry was accepted")


def test_old_section_time_is_stale():
    old = RoadReading("POI033", datetime.now(KST) - timedelta(minutes=16), [
        RoadLink("101", "시험로", "서행", 20.0, [[126.97, 37.55], [126.98, 37.55]]),
    ])
    service = SeoulRoadService(SimpleNamespace(fetch=AsyncMock(return_value=old)))
    with patch("api.services.seoul_road_traffic.QuotaGuard", return_value=object()):
        result = asyncio.run(service.get_area("POI033"))
    assert result["status"] == "stale"
    assert result["features"][0]["properties"]["time_scope"] == "road_section"


def test_recent_road_success_survives_temporary_failure_but_old_data_does_not():
    reading = RoadReading("POI033", datetime.now(KST) - timedelta(minutes=2), [
        RoadLink("101", "시험로", "서행", 20.0, [[126.97, 37.55], [126.98, 37.55]]),
    ])
    provider = SimpleNamespace(fetch=AsyncMock(side_effect=[reading, RuntimeError("temporary"), RuntimeError("temporary")]))
    service = SeoulRoadService(provider)

    async def check():
        first = await service.get_area("POI033")
        assert first["status"] == "ok"
        service._cache["POI033"] = (0, reading)
        fallback = await service.get_area("POI033")
        assert fallback["status"] == "ok"
        assert fallback["observed_at"] == first["observed_at"]
        old = RoadReading("POI033", datetime.now(KST) - timedelta(minutes=16), reading.links)
        service._cache["POI033"] = (0, old)
        unavailable = await service.get_area("POI033")
        assert unavailable["status"] == "unavailable"
        assert unavailable["features"] == []

    with patch("api.services.seoul_road_traffic.QuotaGuard", return_value=object()):
        asyncio.run(check())


def test_road_failure_backoff_and_recovery_without_restart():
    clock = [0.0]
    failing = [False]
    reading = RoadReading("POI033", datetime.now(KST), [
        RoadLink("101", "시험로", "원활", 40.0, [[126.97, 37.55], [126.98, 37.55]]),
    ])

    async def fetch(*_):
        if failing[0]:
            raise RuntimeError("temporary")
        return reading

    provider = SimpleNamespace(fetch=AsyncMock(side_effect=fetch))
    service = SeoulRoadService(provider)

    async def check():
        assert not (await service.get_area("POI033"))["last_success_used"]
        failing[0] = True
        clock[0] = 61
        fallback = await service.get_area("POI033")
        assert fallback["last_success_used"] and fallback["latest_fetch_failed"]
        assert fallback["observed_at"] == reading.observed_at.isoformat()
        await service.get_area("POI033")
        assert provider.fetch.await_count == 2
        failing[0] = False
        clock[0] = 362
        recovered = await service.get_area("POI033")
        assert recovered["status"] == "ok" and not recovered["last_success_used"]
        assert provider.fetch.await_count == 3
        assert "POI033" not in service._failures

    with patch("api.services.seoul_road_traffic.QuotaGuard", return_value=object()), \
         patch("api.services.seoul_road_traffic.monotonic", side_effect=lambda: clock[0]):
        asyncio.run(check())


def test_map_uses_only_approved_area_and_keeps_population_when_roads_fail():
    festival = SimpleNamespace(region_code="SEOUL", lat=37.555, lng=126.975)
    population = SimpleNamespace(status="unavailable", data=None)
    road_fetch = AsyncMock(return_value={"status": "unavailable", "features": []})
    with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
         patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA,), source_url="test")), \
         patch.object(crowd_map, "approved_area_codes", return_value={"POI033"}), \
         patch.object(crowd_map, "needs_human_review", return_value=True), \
         patch.object(crowd_map.seoul_crowd, "uses_real_crowd", return_value=True), \
         patch.object(crowd_map.seoul_crowd, "get_service", return_value=SimpleNamespace(get_area=AsyncMock(return_value=population))), \
         patch.object(crowd_map.seoul_road_traffic, "uses_real_roads", return_value=True), \
         patch.object(crowd_map.seoul_road_traffic, "get_service", return_value=SimpleNamespace(get_area=road_fetch)), \
         patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock(side_effect=RuntimeError)):
        result = asyncio.run(crowd_map.get_crowd_map("fst_000001"))
    road_fetch.assert_awaited_once_with("POI033")
    assert result["layers"]["population"]["status"] == "unavailable"
    assert result["layers"]["road_traffic"]["status"] == "unavailable"


def test_map_publishes_road_lines_as_vehicle_traffic():
    festival = SimpleNamespace(region_code="SEOUL", lat=37.555, lng=126.975)
    road_feature = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[126.97, 37.55], [126.98, 37.55]]},
                    "properties": {"link_id": "101", "congest_level": "서행", "speed_kmh": 20.0,
                                   "observed_at": "2026-12-01T10:00:00+09:00", "time_scope": "road_section"}}
    with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
         patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA,), source_url="test")), \
         patch.object(crowd_map, "approved_area_codes", return_value={"POI033"}), \
         patch.object(crowd_map, "needs_human_review", return_value=True), \
         patch.object(crowd_map.seoul_crowd, "uses_real_crowd", return_value=True), \
         patch.object(crowd_map.seoul_crowd, "get_service", return_value=SimpleNamespace(get_area=AsyncMock(return_value=SimpleNamespace(status="unavailable", data=None)))), \
         patch.object(crowd_map.seoul_road_traffic, "uses_real_roads", return_value=True), \
         patch.object(crowd_map.seoul_road_traffic, "get_service", return_value=SimpleNamespace(get_area=AsyncMock(return_value={"status": "ok", "features": [road_feature]}))), \
         patch.object(crowd_map.facilities, "get_facilities", new=AsyncMock(side_effect=RuntimeError)):
        result = asyncio.run(crowd_map.get_crowd_map("fst_000001"))
    road = result["layers"]["road_traffic"]
    assert road["status"] == "ok"
    assert road["scope"] == "approved_areas_only"
    assert road["features"][0]["geometry"]["coordinates"] == [[126.97, 37.55], [126.98, 37.55]]


def test_map_viewport_selects_observation_areas_and_filters_road_links():
    festival = SimpleNamespace(region_code="SEOUL", lat=37.555, lng=126.975)
    moved_area = SeoulArea("POI044", "이동한 관측 구역", [[[
        (37.60, 127.01), (37.60, 127.03), (37.62, 127.03), (37.60, 127.01),
    ]]])

    def feature(link_id, coordinates):
        return {
            "type": "Feature", "geometry": {"type": "LineString", "coordinates": coordinates},
            "properties": {"link_id": link_id, "observed_at": "2026-12-01T10:00:00+09:00"},
        }

    road_fetch = AsyncMock(return_value={"status": "ok", "features": [
        feature("crossing", [[127.00, 37.61], [127.04, 37.61]]),
        feature("offscreen", [[127.00, 37.64], [127.04, 37.64]]),
    ]})
    with patch.object(crowd_map, "find_festival", new=AsyncMock(return_value=festival)), \
         patch.object(crowd_map, "load_catalog", return_value=SimpleNamespace(areas=(AREA, moved_area), source_url="test")), \
         patch.object(crowd_map, "approved_area_codes", return_value={"POI033"}), \
         patch.object(crowd_map, "needs_human_review", return_value=True), \
         patch.object(crowd_map.seoul_road_traffic, "uses_real_roads", return_value=True), \
         patch.object(crowd_map.seoul_road_traffic, "get_service", return_value=SimpleNamespace(get_area=road_fetch)):
        result = asyncio.run(crowd_map.get_crowd_map(
            "fst_000001", include_population=False, include_metro_access=False,
            road_viewport=(37.60, 127.01, 37.62, 127.03),
        ))
        wide_result = asyncio.run(crowd_map.get_crowd_map(
            "fst_000001", include_population=False, include_metro_access=False,
            road_viewport=(37.40, 126.80, 37.80, 127.20),
        ))
    road_fetch.assert_awaited_once_with("POI044")
    road = result["layers"]["road_traffic"]
    assert road["scope"] == "viewport"
    assert [item["properties"]["link_id"] for item in road["features"]] == ["crossing"]
    assert wide_result["layers"]["road_traffic"]["reason"] == "viewport_too_wide"
