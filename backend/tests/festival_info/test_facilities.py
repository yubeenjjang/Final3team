from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.schemas.festival_info import FacilityItem, SourceError
from api.services import facilities

URL = "/api/v1/festivals/fst_000001/facilities"


def test_facility_categories_distance_limit_and_unsupported(monkeypatch):
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setattr(facilities, "nearby_facility_items", AsyncMock(return_value=[
        FacilityItem(facility_id="far", category="parking", name="먼 주차장", lat=37.9, lng=127.0, source="test", distance_m=0),
        FacilityItem(facility_id="b", category="parking", name="두 번째", lat=37.576, lng=126.977, source="test", distance_m=0),
        FacilityItem(facility_id="a", category="parking", name="첫 번째", lat=37.5759, lng=126.9768, source="test", distance_m=0),
    ]))
    with TestClient(app) as client:
        response = client.get(URL, params={"categories": "parking,locker,parking", "limit_per_category": 1})
    assert response.status_code == 200
    body = response.json()
    assert body["is_mock"] is False
    assert body["categories_status"] == {"parking": "ok", "locker": "unsupported"}
    assert len(body["items"]) == 1
    assert body["items"][0]["facility_id"] == "a"


def test_facility_validation_and_unverified(monkeypatch):
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setattr(facilities, "nearby_facility_items", AsyncMock(return_value=[]))
    monkeypatch.setattr(facilities.kakao_places, "nearby_places", AsyncMock(return_value=[]))
    with TestClient(app) as client:
        assert client.get(URL, params={"categories": "parking,bogus"}).status_code == 422
        assert client.get(URL, params={"radius_m": 99}).status_code == 422
        assert client.get(URL, params={"limit_per_category": 51}).status_code == 422
        body = client.get(URL, params={"categories": "parking,accommodation"}).json()
    assert body["categories_status"] == {"parking": "ok", "accommodation": "ok"}
    assert body["items"] == []
    assert body["status"] == "ok"
    assert body["error"] is None


def _kakao_item(category, facility_id):
    return FacilityItem(
        facility_id=f"kakao:{facility_id}", category=category, name=facility_id,
        lat=37.576, lng=126.977, distance_m=120.0, source="kakao_local",
    )


def test_kakao_fallback_only_for_empty_subway_parking_hospital(monkeypatch):
    """시설 DB에 없는 지역(서울 밖)은 지하철역·주차장·병원만 카카오로 보충한다."""
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    monkeypatch.setattr(facilities, "nearby_facility_items", AsyncMock(return_value=[
        FacilityItem(facility_id="p1", category="parking", name="공영주차장", lat=37.5759, lng=126.9768, source="test", distance_m=0),
    ]))
    calls = []

    async def fake_places(category, lat, lng, radius_m, limit, *, festival_id):
        calls.append(category)
        return [_kakao_item(category, f"{category}_1")]

    monkeypatch.setattr(facilities.kakao_places, "nearby_places", fake_places)
    with TestClient(app) as client:
        body = client.get(URL, params={"categories": "subway_station,bus_stop,parking,hospital,toilet"}).json()
    assert sorted(calls) == ["hospital", "subway_station"]  # DB에 있는 주차장·카카오 분류 없는 버스·화장실은 안 부름
    assert body["categories_status"] == {
        "subway_station": "ok", "bus_stop": "unverified", "parking": "ok", "hospital": "ok", "toilet": "unverified",
    }
    assert {item["facility_id"] for item in body["items"]} == {"p1", "kakao:subway_station_1", "kakao:hospital_1"}
    assert body["status"] == "ok"
    assert any("카카오" in notice for notice in body["notices"])


@pytest.mark.parametrize("code", ["SOURCE_RETRY_DELAYED", "SOURCE_HTTP_ERROR"])
def test_kakao_fallback_failure_preserves_other_categories(monkeypatch, code):
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    parking = _kakao_item("parking", "parking")
    monkeypatch.setattr(facilities, "nearby_facility_items", AsyncMock(return_value=[parking]))
    monkeypatch.setattr(facilities.kakao_places, "align_facilities", AsyncMock(return_value=[parking]))
    error = SourceError(code=code, message="공급원 조회 실패", retryable=False)
    monkeypatch.setattr(facilities.kakao_places, "nearby_places", AsyncMock(
        side_effect=facilities.kakao_places.PlaceLookupError(error),
    ))
    with TestClient(app) as client:
        response = client.get(URL, params={"categories": "subway_station,parking,locker"})
    assert response.status_code == 200
    body = response.json()
    assert body["categories_status"] == {"subway_station": "unavailable", "parking": "ok", "locker": "unsupported"}
    assert body["status"] == "unavailable"
    assert body["error"]["code"] == code
    assert [item["facility_id"] for item in body["items"]] == ["kakao:parking"]


def test_kakao_fallback_not_called_in_mock_mode(monkeypatch):
    monkeypatch.setenv("FACILITIES_PROVIDER", "mock")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    places = AsyncMock(return_value=[])
    monkeypatch.setattr(facilities.kakao_places, "nearby_places", places)
    with TestClient(app) as client:
        assert client.get(URL, params={"categories": "subway_station,parking,hospital"}).status_code == 200
    places.assert_not_called()


@pytest.mark.parametrize(("category", "source", "ref_code"), [
    ("bus_stop", "seoul_bus_stop", "01123"),
    ("subway_station", "seoul_subway_station", "0533"),
])
def test_facility_coordinates_use_kakao_match_and_keep_seoul_metadata(monkeypatch, category, source, ref_code):
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    original = FacilityItem(
        facility_id="bus1", category=category, name="청계광장 정류소",
        lat=37.5690, lng=126.9770, source=source, ref_code=ref_code, distance_m=0,
    )
    aligned = original.model_copy(update={
        "lat": 37.5692,
        "lng": 126.9776,
        "extra": {"coordinate_source": "kakao_local", "kakao_place_id": "123"},
    })
    monkeypatch.setattr(facilities, "nearby_facility_items", AsyncMock(return_value=[original]))
    align = AsyncMock(return_value=[aligned])
    monkeypatch.setattr(facilities.kakao_places, "align_facilities", align)

    with TestClient(app) as client:
        body = client.get(URL, params={"categories": category}).json()

    assert len(body["items"]) == 1
    item = body["items"][0]
    assert (item["lat"], item["lng"]) == (37.5692, 126.9776)
    assert item["ref_code"] == ref_code
    assert item["source"] == source
    assert item["extra"]["coordinate_source"] == "kakao_local"
    assert any("카카오" in notice for notice in body["notices"])


@pytest.mark.parametrize(("category", "source", "original_lat"), [
    ("bus_stop", "seoul_bus_stop", 37.5767),
    ("subway_station", "seoul_subway_station", 37.5765),
])
def test_alignment_keeps_facility_inside_requested_radius(monkeypatch, category, source, original_lat):
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.delenv("FESTIVAL_DATA", raising=False)
    original = FacilityItem(
        facility_id="station1", category=category, name="가까운 정류 지점",
        lat=original_lat, lng=126.9768, source=source, ref_code="0510", distance_m=0,
    )
    aligned = original.model_copy(update={
        "lat": 37.5770, "extra": {"coordinate_source": "kakao_local", "kakao_place_id": "123"},
    })
    monkeypatch.setattr(facilities, "nearby_facility_items", AsyncMock(return_value=[original]))
    monkeypatch.setattr(facilities.kakao_places, "align_facilities", AsyncMock(return_value=[aligned]))

    with TestClient(app) as client:
        body = client.get(URL, params={"categories": category, "radius_m": 100}).json()

    assert body["categories_status"] == {category: "ok"}
    [item] = body["items"]
    assert (item["lat"], item["lng"], item["extra"]) == (original.lat, original.lng, {})
    assert item["distance_m"] <= 100
    assert not any("카카오" in notice for notice in body["notices"])
