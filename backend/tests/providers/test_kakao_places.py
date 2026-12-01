import asyncio

import httpx2
import pytest

from api.providers import kakao_places
from api.providers.quota import QuotaGuard
from api.schemas.festival_info import FacilityItem


@pytest.fixture
def mock_kakao(monkeypatch, tmp_path):
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(tmp_path / "route_quota.json"))
    monkeypatch.setenv("ROUTE_KAKAO_LOCAL_DAILY_LIMIT", "1000")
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
