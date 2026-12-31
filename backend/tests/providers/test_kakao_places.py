import asyncio
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from fastapi.testclient import TestClient

from api.providers import kakao_places
from api.providers.quota import QuotaGuard
from api.schemas.festival_info import FacilityItem


@pytest.fixture
def mock_kakao(monkeypatch, tmp_path):
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(tmp_path / "route_quota.json"))
    monkeypatch.setenv("ROUTE_KAKAO_LOCAL_DAILY_LIMIT", "1000")
    monkeypatch.setattr(kakao_places, "_PLACE_CACHE", kakao_places.MemorySourceCache(kakao_places.monotonic))
    monkeypatch.setattr(kakao_places, "_rate_limited_until", 0.0)
    client_type = httpx2.AsyncClient

    def configure(handler):
        def client(**kwargs):
            return client_type(transport=httpx2.MockTransport(handler), **kwargs)

        monkeypatch.setattr(kakao_places.httpx2, "AsyncClient", client)

    return configure


def _stop() -> FacilityItem:
    return FacilityItem(
        facility_id="bus1", category="bus_stop", name="청계광장 정류소",
        lat=37.5690, lng=126.9770, distance_m=100, source="seoul_bus_stop", ref_code="01123",
    )


def test_transport_alignment_caps_cold_calls_and_reuses_cache(mock_kakao):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(200, json={"documents": []})

    mock_kakao(handler)
    items = [
        _stop().model_copy(update={"facility_id": str(index), "name": f"정류장 {index}", "distance_m": index})
        for index in range(20)
    ]

    async def run():
        assert await kakao_places.align_facilities(items) == items
        assert len(calls) == 5
        assert await kakao_places.align_facilities(items) == items
        assert len(calls) == 5
        assert QuotaGuard().status()["kakao_local"]["used"] == 5

    asyncio.run(run())


def test_fallback_empty_cache_and_quota_failure_are_distinct(mock_kakao, monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(200, json={"documents": []})

    mock_kakao(handler)
    monkeypatch.setenv("ROUTE_KAKAO_LOCAL_DAILY_LIMIT", "1")

    async def run():
        args = ("subway_station", 37.569, 126.977, 500, 10)
        assert await kakao_places.nearby_places(*args) == []
        assert await kakao_places.nearby_places(*args) == []
        with pytest.raises(kakao_places.PlaceLookupError) as exc:
            await kakao_places.nearby_places("parking", *args[1:])
        assert exc.value.error.code == "SOURCE_RETRY_DELAYED"
        assert len(calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize(("status", "code", "calls"), [
    (429, "SOURCE_RETRY_DELAYED", 1),
    (503, "SOURCE_HTTP_ERROR", 2),
])
def test_fallback_supplier_errors_are_not_cached_as_empty(mock_kakao, monkeypatch, status, code, calls):
    handler = AsyncMock()
    monkeypatch.setattr(kakao_places, "record_result", handler)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx2.Response(status, json={})

    mock_kakao(respond)

    async def run():
        for _ in range(2):
            with pytest.raises(kakao_places.PlaceLookupError) as exc:
                await kakao_places.nearby_places("subway_station", 37.569, 126.977, 500, 10)
            assert exc.value.error.code == code
        assert len(requests) == calls
        assert handler.await_args.kwargs["error_code"] == code
        assert (handler.await_args.kwargs["cooldown_until"] is not None) == (status == 429)

    asyncio.run(run())


def _document(name, *, place_id="matched", lat="37.5692", lng="126.9773", code=""):
    return {
        "id": place_id, "place_name": name, "x": lng, "y": lat,
        "category_group_code": code,
        "category_name": "교통,수송 > 교통시설 > 버스정류장" if not code else "",
    }


def test_align_bus_stop_uses_only_near_matching_kakao_bus_stop(mock_kakao):
    def handler(request):
        assert request.url.params["query"] == "청계광장 정류소 버스정류장"
        assert request.url.params["radius"] == "60"
        return httpx2.Response(200, json={"documents": [
            _document("청계광장", code="AT4"),
            _document("청계광장 버스정류장", place_id="farther", lat="37.5694"),
            _document("청계광장 버스정류장"),
        ]})

    mock_kakao(handler)
    original = _stop()
    [item] = asyncio.run(kakao_places.align_facilities([original]))

    assert (item.lat, item.lng) == (37.5692, 126.9773)
    assert (item.facility_id, item.name, item.ref_code, item.source) == (
        original.facility_id, original.name, "01123", "seoul_bus_stop",
    )
    assert item.extra == {"coordinate_source": "kakao_local", "kakao_place_id": "matched"}
    assert QuotaGuard().status()["kakao_local"]["used"] == 1


@pytest.mark.parametrize("documents", [
    [_document("시청앞 버스정류장"), _document("청계광장입구 버스정류장")],
    [_document("청계광장 버스정류장", lat="37.5700")],
    [None, _document("청계광장 버스정류장", lat="NaN"), _document("청계광장 버스정류장", lng="1269")],
])
def test_align_bus_stop_keeps_original_on_invalid_match(mock_kakao, documents):
    mock_kakao(lambda _: httpx2.Response(200, json={"documents": documents}))
    original = _stop()
    [item] = asyncio.run(kakao_places.align_facilities([original]))
    assert item is original


def test_align_bus_stops_do_not_snap_distinct_ars_codes_to_one_place(mock_kakao):
    mock_kakao(lambda _: httpx2.Response(200, json={"documents": [_document("청계광장 버스정류장")]}))
    first = _stop()
    second = first.model_copy(update={"facility_id": "bus2", "ref_code": "01124", "lat": 37.5695})
    items = asyncio.run(kakao_places.align_facilities([first, second]))
    assert items[0] is first and items[1] is second


@pytest.mark.parametrize(("category", "name", "kakao_name", "code", "radius_m", "matched_lat"), [
    ("subway_station", "서울대입구역", "서울대입구(관악구청)역 2호선", "SW8", 150, "37.5701"),
    ("parking", "세종로 공영주차장", "세종로공영주차장", "PK6", 60, "37.5692"),
    ("hospital", "서울대학교병원", "서울대학교병원", "HP8", 60, "37.5692"),
])
def test_align_facility_with_category_and_exact_normalized_name(
    mock_kakao, category, name, kakao_name, code, radius_m, matched_lat,
):
    original = _stop().model_copy(update={
        "category": category, "name": name, "extra": {"public_code": "original"},
    })

    def handler(request):
        assert request.url.path.endswith("/keyword.json")
        assert request.url.params["category_group_code"] == code
        assert request.url.params["query"] == name
        assert request.url.params["radius"] == str(radius_m)
        return httpx2.Response(200, json={"documents": [
            _document(kakao_name, place_id="wrong-category", code="AT4", lat="37.5690"),
            _document(f"{name} (1번 출구)", place_id="exit", code=code, lat="37.5690"),
            _document(kakao_name, code=code, lat=matched_lat),
        ]})

    mock_kakao(handler)
    [item] = asyncio.run(kakao_places.align_facilities([original]))
    assert (item.lat, item.lng) == (float(matched_lat), 126.9773)
    assert item.extra == {"public_code": "original", "coordinate_source": "kakao_local", "kakao_place_id": "matched"}


def test_align_skips_non_matching_categories_without_spending_quota(mock_kakao):
    def unexpected_request(_):
        pytest.fail("원본을 쓰는 시설은 카카오에 요청하지 않아야 해요.")

    mock_kakao(unexpected_request)
    originals = [_stop().model_copy(update={"category": c}) for c in ("bike_zone", "toilet", "emergency")]
    assert asyncio.run(kakao_places.align_facilities(originals)) is originals
    assert QuotaGuard().status()["kakao_local"]["used"] == 0


def test_align_skips_lookup_without_rest_key(mock_kakao, monkeypatch):
    monkeypatch.delenv("KAKAO_REST_API_KEY")

    def unexpected_request(_):
        pytest.fail("키가 없으면 카카오에 요청하지 않아야 해요.")

    mock_kakao(unexpected_request)
    originals = [_stop()]
    assert asyncio.run(kakao_places.align_facilities(originals)) is originals
    assert QuotaGuard().status()["kakao_local"]["used"] == 0


def test_nearby_search_and_alignment_share_daily_quota(mock_kakao, monkeypatch):
    monkeypatch.setenv("ROUTE_KAKAO_LOCAL_DAILY_LIMIT", "1")

    def handler(request):
        assert request.url.path.endswith("/category.json")
        return httpx2.Response(200, json={"documents": [_document("장소", code="AT4")]})

    mock_kakao(handler)
    original = _stop()

    async def search():
        places = await kakao_places.nearby_places("attraction", original.lat, original.lng, 100, 1)
        assert len(places) == 1
        [item] = await kakao_places.align_facilities([original])
        assert item is original

    asyncio.run(search())
    assert QuotaGuard().status()["kakao_local"]["used"] == 1


@pytest.mark.parametrize("payload", [None, {"documents": {}}, []])
def test_align_keeps_original_on_malformed_response(mock_kakao, payload):
    mock_kakao(lambda _: httpx2.Response(200, json=payload))
    original = _stop()
    [item] = asyncio.run(kakao_places.align_facilities([original]))
    assert item is original


def _nearby_document(place_id, north_m, road=None):
    origin = _stop()
    return {
        **_document(place_id, place_id=place_id, lat=str(origin.lat + north_m / 111_195), lng=str(origin.lng)),
        "road_address_name": road or "",
        "address_name": "서울 종로구 가상동 1",
    }


def _map_response(mock_kakao, documents):
    calls = []

    def handler(request):
        assert request.url.path.endswith("/category.json")
        params = request.url.params
        calls.append(params)
        assert params["sort"] == "distance"
        center = float(params["y"]), float(params["x"])
        radius, page, size = (int(params[name]) for name in ("radius", "page", "size"))
        matches = []
        for doc in documents:
            distance = kakao_places.distance_m(*center, float(doc["y"]), float(doc["x"]))
            if distance <= radius:
                matches.append((distance, doc))
        matches.sort(key=lambda match: match[0])
        return httpx2.Response(200, json={
            "meta": {"is_end": len(matches) <= size * page},
            "documents": [
                {**doc, "distance": str(round(distance))}
                for distance, doc in matches[size * (page - 1):size * page]
            ],
        })

    mock_kakao(handler)
    return calls


def _places(category="accommodation", radius=1500, limit=10, festival_id="festival-a"):
    origin = _stop()
    return kakao_places.nearby_places(
        category, origin.lat, origin.lng, radius, limit, festival_id=festival_id,
    )


def test_nearby_groups_by_coordinates_or_road_building_number(mock_kakao):
    _map_response(mock_kakao, [
        _nearby_document("closest", 59, "서울 종로구 세종대로 136 (가상몰)"),
        _nearby_document("near-coordinate", 81, "서울 종로구 세종대로 140"),
        _nearby_document("same-building", 115, "서울  종로구 세종대로 １３６ 지하 1층"),
        _nearby_document("different-building", 155, "서울 종로구 세종대로 136-1"),
        _nearby_document("same-lot-a", 190),
        _nearby_document("same-lot-b", 240),
    ])
    items = asyncio.run(_places(radius=300))

    assert [item.name for item in items] == ["closest", "different-building", "same-lot-a", "same-lot-b"]
    assert items[0].address == "서울 종로구 세종대로 136 (가상몰)"


@pytest.mark.parametrize(("category", "code"), [("accommodation", "AD5"), ("attraction", "AT4")])
def test_nearby_distributes_ten_across_distance_bands(mock_kakao, category, code):
    documents = [
        _nearby_document(f"place-{north_m}", north_m)
        for north_m in (60, 110, 160, 210, 260, 290, 390, 450, 510, 570, -790, -900, -1030, -1300, -1600)
    ]
    calls = _map_response(mock_kakao, documents)
    items = asyncio.run(_places(category))

    assert [item.distance_m for item in items] == [60, 110, 160, 210, 390, 450, 510, 790, 900, 1030]
    assert len(calls) == 3
    assert {call["category_group_code"] for call in calls} == {code}
    assert QuotaGuard().status()["kakao_local"]["used"] == 3


def test_nearby_fills_empty_band_from_other_bands(mock_kakao):
    calls = _map_response(mock_kakao, [
        _nearby_document(f"place-{north_m}", north_m)
        for north_m in (60, 110, 160, 210, 260, 290, -790, -900, -1030, -1200, -1350)
    ])
    items = asyncio.run(_places())

    assert [item.distance_m for item in items] == [60, 110, 160, 210, 260, 290, 790, 900, 1030, 1200]
    assert len(calls) == 4


def test_nearby_caps_queries_and_uses_at_most_page_two(mock_kakao):
    calls = _map_response(mock_kakao, [
        *(_nearby_document(f"mall-{index}", 59 + index, "서울 종로구 세종대로 136") for index in range(23)),
        _nearby_document("next-building", 150, "서울 종로구 세종대로 143"),
    ])
    items = asyncio.run(_places(limit=50))

    assert [item.name for item in items] == ["mall-0", "next-building"]
    assert len(calls) == 4
    assert sorted(int(call["page"]) for call in calls) == [1, 1, 1, 2]
    assert QuotaGuard().status()["kakao_local"]["used"] == 4


def test_nearby_cache_reuses_results_for_ten_minutes_and_coalesces_requests(mock_kakao, monkeypatch):
    now = 100.0
    monkeypatch.setattr(kakao_places, "_PLACE_CACHE", kakao_places.MemorySourceCache(lambda: now))
    calls = _map_response(mock_kakao, [_nearby_document("place", 100)])

    async def search():
        nonlocal now
        first, concurrent = await asyncio.gather(_places(radius=300), _places(radius=300))
        assert len(first) == 1
        assert first == concurrent
        now += 599
        assert await _places(radius=300) == first
        assert len(calls) == QuotaGuard().status()["kakao_local"]["used"] == 1
        assert (await _places("attraction", radius=300))[0].category == "attraction"
        assert await _places(radius=200) == first
        assert await _places(radius=300, festival_id="festival-b") == first
        assert len(calls) == 4
        now += 1
        assert await _places(radius=300) == first
        assert len(calls) == 5

    asyncio.run(search())


def test_facilities_endpoint_reuses_both_categories_and_returns_distance_order(mock_kakao, monkeypatch):
    from api.main import app
    from api.services import facilities

    origin = _stop()
    festival = SimpleNamespace(lat=origin.lat, lng=origin.lng, region_code="SEOUL")
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.setattr(facilities, "find_festival", AsyncMock(return_value=festival))
    calls = _map_response(mock_kakao, [
        _nearby_document("near", 100),
        _nearby_document("middle", 500),
        _nearby_document("far", -1100),
    ])
    url = "/api/v1/festivals/fst_000001/facilities"
    params = {"categories": "accommodation,attraction", "radius_m": 1500, "limit_per_category": 10}

    with TestClient(app) as client:
        first = client.get(url, params=params)
        second = client.get(url, params=params)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert [item["distance_m"] for item in first.json()["items"]] == [100, 100, 500, 500, 1100, 1100]
    assert Counter(call["category_group_code"] for call in calls) == {"AD5": 4, "AT4": 4}
