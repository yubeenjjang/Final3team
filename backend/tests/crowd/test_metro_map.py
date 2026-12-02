from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from api.providers.route_base import KST
from api.services import metro_map


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["여유", "보통", "약간 붐빔", "붐빔"])
async def test_shared_area_uses_one_real_reading_for_two_stations(monkeypatch, level):
    area = SimpleNamespace(code="POI001", name="공식 구역")
    stations = [{"station_id": code, "name": "시험역", "line": line, "lat": 37.5, "lng": 127.0}
                for code, line in (("0101", "1호선"), ("0201", "2호선"))]
    calls = []

    async def get_area(value):
        calls.append(value.code)
        data = SimpleNamespace(congest_level=level, population_min=100, population_max=200,
                               observed_at=datetime.now(KST) - timedelta(minutes=5))
        return SimpleNamespace(status="ok", data=data)

    async def festival(_):
        return SimpleNamespace(region_code="SEOUL", lat=37.5, lng=127.0)

    monkeypatch.setattr(metro_map, "find_festival", festival)
    monkeypatch.setattr(metro_map, "_nearby", lambda *_: stations)
    monkeypatch.setattr(metro_map, "load_catalog", lambda: SimpleNamespace(areas=(area,)))
    monkeypatch.setattr(metro_map, "_map_area", lambda *_: ((area,), 0.0, None))
    monkeypatch.setattr(metro_map.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(metro_map.seoul_crowd, "get_service", lambda: SimpleNamespace(get_area=get_area))

    result = await metro_map.list_stations("fst_test")
    assert result["unique_area_lookups"] == 1
    assert calls == ["POI001"]
    assert [station["crowd"]["level"] for station in result["stations"]] == [level, level]
    assert all(station["crowd"]["area_code"] == "POI001" for station in result["stations"])


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["outside", "stale", "missing_time", "unknown_level", "api_failure"])
async def test_uncertain_or_invalid_data_is_unknown(monkeypatch, case):
    area = SimpleNamespace(code="POI001", name="공식 구역")
    station = {"station_id": "0101", "name": "시험역", "line": "1호선", "lat": 37.5, "lng": 127.0}

    async def festival(_):
        return SimpleNamespace(region_code="SEOUL", lat=37.5, lng=127.0)

    async def get_area(_):
        if case == "api_failure":
            raise RuntimeError("provider failed")
        observed = None if case == "missing_time" else datetime.now(KST) - timedelta(minutes=46 if case == "stale" else 5)
        data = SimpleNamespace(congest_level="unknown" if case == "unknown_level" else "보통",
                               population_min=100, population_max=200, observed_at=observed)
        return SimpleNamespace(status="stale" if case == "stale" else "ok", data=data)

    monkeypatch.setattr(metro_map, "find_festival", festival)
    monkeypatch.setattr(metro_map, "_nearby", lambda *_: [station])
    monkeypatch.setattr(metro_map, "load_catalog", lambda: SimpleNamespace(areas=(area,)))
    monkeypatch.setattr(metro_map, "_map_area", lambda *_: ((), 0.0, "no_official_area")
                        if case == "outside" else ((area,), 0.0, None))
    monkeypatch.setattr(metro_map.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(metro_map.seoul_crowd, "get_service", lambda: SimpleNamespace(get_area=get_area))

    result = await metro_map.list_stations("fst_test")
    crowd = result["stations"][0]["crowd"]
    assert crowd["status"] == "unavailable"
    assert crowd["level"] is None
    assert crowd["reason"] == {
        "outside": "no_official_area", "stale": "stale",
        "missing_time": "invalid_observed_at", "unknown_level": "invalid_level", "api_failure": "api_unavailable",
    }[case]


@pytest.mark.asyncio
async def test_one_area_failure_does_not_hide_other_station(monkeypatch):
    areas = (SimpleNamespace(code="POI001", name="정상 구역"), SimpleNamespace(code="POI002", name="실패 구역"))
    stations = [{"station_id": "0101", "name": "첫째", "line": "1호선", "lat": 37.5, "lng": 127.0},
                {"station_id": "0201", "name": "둘째", "line": "2호선", "lat": 37.6, "lng": 127.1}]

    async def festival(_):
        return SimpleNamespace(region_code="SEOUL", lat=37.5, lng=127.0)

    async def get_area(area):
        if area.code == "POI002":
            raise RuntimeError("one source failed")
        return SimpleNamespace(status="ok", data=SimpleNamespace(congest_level="여유", population_min=100,
            population_max=200, observed_at=datetime.now(KST) - timedelta(minutes=1)))

    monkeypatch.setattr(metro_map, "find_festival", festival)
    monkeypatch.setattr(metro_map, "_nearby", lambda *_: stations)
    monkeypatch.setattr(metro_map, "load_catalog", lambda: SimpleNamespace(areas=areas))
    monkeypatch.setattr(metro_map, "_map_area", lambda station, *_: ((areas[0],), 0.0, None)
                        if station["lat"] == 37.5 else ((areas[1],), 0.0, None))
    monkeypatch.setattr(metro_map.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(metro_map.seoul_crowd, "get_service", lambda: SimpleNamespace(get_area=get_area))
    result = await metro_map.list_stations("fst_test")
    assert [item["crowd"]["status"] for item in result["stations"]] == ["ok", "unavailable"]
    assert result["stations"][0]["crowd"]["level"] == "여유"
    assert result["stations"][1]["crowd"]["reason"] == "api_unavailable"


@pytest.mark.parametrize("station_id, expected_code, expected_reason", [
    ("0423", "POI091", None), ("0321", "POI091", None),
    ("0203", "POI006", None), ("0320", "POI006", None),
    ("0424", "POI003", None), ("0322", "POI091", None),
    ("0204", "POI060", "competing_areas"), ("2536", "POI060", "competing_areas"),
])
def test_real_station_polygon_mapping(station_id, expected_code, expected_reason):
    from api.services.metro_station_access import load_stations
    from api.services.seoul_areas import load_catalog

    station = next(item for item in load_stations() if item["station_id"] == station_id)
    areas, distance, reason = metro_map._map_area(station, load_catalog().areas)
    assert (areas[0].code if areas else None) == expected_code
    assert reason == expected_reason
    assert 0 <= distance <= metro_map.AREA_RADIUS_M
    if expected_reason == "competing_areas":
        assert [area.code for area in areas] == ["POI060", "POI006"]


def test_second_area_just_outside_radius_still_competes(monkeypatch):
    area_a = SimpleNamespace(code="POI001", polygons=[object()])
    area_b = SimpleNamespace(code="POI002", polygons=[object()])
    monkeypatch.setattr(metro_map, "_lat_lng_scales", lambda *_: (1, 1))
    monkeypatch.setattr(metro_map, "_polygon_distance", lambda polygon, *_: (249.9 if polygon is area_a.polygons[0] else 252.7, 0))
    areas, _, reason = metro_map._map_area({"lat": 37.5, "lng": 127.0}, (area_a, area_b))
    assert [area.code for area in areas] == ["POI001", "POI002"]
    assert reason == "competing_areas"


@pytest.mark.asyncio
@pytest.mark.parametrize("station_id, expected_within", [("0204", [True, False]), ("2536", [True, True])])
async def test_multiple_areas_keep_separate_official_readings(monkeypatch, station_id, expected_within):
    from api.services.metro_station_access import load_stations

    station = next(item for item in load_stations() if item["station_id"] == station_id)
    calls = []

    async def festival(_):
        return SimpleNamespace(region_code="SEOUL", lat=station["lat"], lng=station["lng"])

    async def get_area(area):
        calls.append(area.code)
        return SimpleNamespace(status="ok", data=SimpleNamespace(
            congest_level="여유" if area.code == "POI060" else "보통",
            population_min=100 if area.code == "POI060" else 1000,
            population_max=200 if area.code == "POI060" else 2000,
            observed_at=datetime.now(KST) - timedelta(minutes=5)))

    monkeypatch.setattr(metro_map, "find_festival", festival)
    monkeypatch.setattr(metro_map, "_nearby", lambda *_: [station])
    monkeypatch.setattr(metro_map.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(metro_map.seoul_crowd, "get_service", lambda: SimpleNamespace(get_area=get_area))

    result = await metro_map.list_stations("fst_test")
    crowd = result["stations"][0]["crowd"]
    assert crowd["status"] == "multiple"
    assert crowd["level"] is None
    assert result["unique_area_lookups"] == 2
    assert calls == ["POI060", "POI006"]
    assert [area["within_radius"] for area in crowd["areas"]] == expected_within
    assert [area["level"] for area in crowd["areas"]] == ["여유", "보통"]
    assert crowd["areas"][1]["distance_m"] > crowd["areas"][0]["distance_m"]


@pytest.mark.asyncio
@pytest.mark.parametrize("all_failed", [False, True])
async def test_multiple_areas_handle_partial_and_total_api_failure(monkeypatch, all_failed):
    from api.services.metro_station_access import load_stations

    station = next(item for item in load_stations() if item["station_id"] == "0204")

    async def festival(_):
        return SimpleNamespace(region_code="SEOUL", lat=station["lat"], lng=station["lng"])

    async def get_area(area):
        if all_failed or area.code == "POI006":
            raise RuntimeError("source failed")
        return SimpleNamespace(status="ok", data=SimpleNamespace(
            congest_level="여유", population_min=100, population_max=200,
            observed_at=datetime.now(KST) - timedelta(minutes=5)))

    monkeypatch.setattr(metro_map, "find_festival", festival)
    monkeypatch.setattr(metro_map, "_nearby", lambda *_: [station])
    monkeypatch.setattr(metro_map.seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(metro_map.seoul_crowd, "get_service", lambda: SimpleNamespace(get_area=get_area))

    crowd = (await metro_map.list_stations("fst_test"))["stations"][0]["crowd"]
    assert crowd["status"] == ("unavailable" if all_failed else "multiple")
    assert [area["status"] for area in crowd["areas"]] == (
        ["unavailable", "unavailable"] if all_failed else ["ok", "unavailable"])
    assert crowd["areas"][1]["reason"] == "api_unavailable"
