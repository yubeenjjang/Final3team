import asyncio

import httpx2

from api.providers import kakao_places
from api.schemas.festival_info import FacilityItem


def _stop() -> FacilityItem:
    return FacilityItem(
        facility_id="bus1", category="bus_stop", name="청계광장 정류소",
        lat=37.5690, lng=126.9770, distance_m=100, source="seoul_bus_stop", ref_code="01123",
    )


def test_align_bus_stop_uses_only_near_matching_kakao_bus_stop(monkeypatch):
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.params["query"] == "청계광장 정류소 버스정류장"
        return httpx2.Response(200, json={"documents": [
            {
                "id": "wrong-category", "place_name": "청계광장", "category_name": "관광명소",
                "x": "126.9771", "y": "37.5691",
            },
            {
                "id": "matched", "place_name": "청계광장 버스정류장",
                "category_name": "교통,수송 > 교통시설 > 버스정류장",
                "x": "126.9773", "y": "37.5692",
            },
        ]})

    class Client(httpx2.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx2.MockTransport(handler), timeout=kwargs.get("timeout"))

    monkeypatch.setattr(kakao_places.httpx2, "AsyncClient", Client)
    items, matched = asyncio.run(kakao_places.align_bus_stops([_stop()]))

    assert matched == 1
    assert (items[0].lat, items[0].lng) == (37.5692, 126.9773)
    assert items[0].ref_code == "01123"
    assert items[0].extra == {"coordinate_source": "kakao_local", "kakao_place_id": "matched"}


def test_align_bus_stop_keeps_original_when_name_does_not_match(monkeypatch):
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")

    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"documents": [{
            "id": "other", "place_name": "시청앞 버스정류장",
            "category_name": "교통,수송 > 교통시설 > 버스정류장",
            "x": "126.9771", "y": "37.5691",
        }]})

    class Client(httpx2.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx2.MockTransport(handler), timeout=kwargs.get("timeout"))

    monkeypatch.setattr(kakao_places.httpx2, "AsyncClient", Client)
    original = _stop()
    items, matched = asyncio.run(kakao_places.align_bus_stops([original]))

    assert matched == 0
    assert items[0] is original
