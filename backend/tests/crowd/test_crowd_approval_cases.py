"""혼잡 구역 승인 기준 대표 사례 2건(자동 승인 · 경계 검토) 검증.

강사 11/27 피드백 4·5번에 따라 실제 공식 구역 자료(`seoul_areas.json`, 121곳)와
실제 매핑 파일(`seoul_crowd_mapping.json`, 188건)을 사용해 두 대표 사례를 확인한다.
외부 서울시 API는 호출하지 않고 `httpx2.MockTransport`로 모의 응답한다.
"""

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import httpx2
import pytest

from api.mocks.store import festivals
from api.providers.seoul_citydata import SeoulCityData
from api.services import seoul_crowd, seoul_crowd_mapping
from api.services.seoul_areas import (
    BOUNDARY_REVIEW_DISTANCE_M,
    SeoulArea,
    _lat_lng_scales,
    _polygon_distance,
    classify_areas,
    load_catalog,
)
from api.services.seoul_crowd import SeoulCrowdService

_BASE_FESTIVAL_ID = "fst_000001"
_NOW = datetime.fromisoformat("2026-11-19T17:26:00+09:00")
_TEST_KEY = "TEST_KEY_DO_NOT_USE"

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_OFFICIAL_MAPPING_PATH = _BACKEND_DIR / "api" / "data" / "seoul_crowd_mapping.json"
_TOURAPI_FIXTURE_PATH = _BACKEND_DIR / "tests" / "recommend" / "fixtures" / "축제_실제데이터_한국춤_빛초롱.json"

# 사례 1: 자동 승인 — 서울한국춤페스티벌 (12/8 대표 축제, 매핑 미등록 신규 축제)
_DANCE_FESTIVAL_ID = "fst_01M8CTH3WSE4YSK36D81HYHP22"
_DANCE_LAT = 37.5595422700
_DANCE_LNG = 126.9947387353
_DANCE_ADDRESS = "서울특별시 중구 퇴계로34길 28 (필동2가)"
_DANCE_VENUE = "서울남산국악당, 남산골한옥마을 천우각 일대"

# 사례 2: 경계 검토 — 쿼드, 연극의 질문들：〈화염〉 (매핑 review_required, near_boundary)
_HWAYEOM_FESTIVAL_ID = "fst_01M835BNYT86BT58734QGGXYWV"
_HWAYEOM_LAT = 37.583699
_HWAYEOM_LNG = 127.003717
_HWAYEOM_VENUE = "대학로극장 쿼드"


def _observed_body(area_code: str) -> dict:
    path = Path(__file__).with_name("fixtures") / "citydata_ppltn_observed.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    body["SeoulRtd.citydata_ppltn"][0]["AREA_CD"] = area_code
    return body


def _request_area(request: httpx2.Request) -> str:
    assert request.url.path.split("/")[2:-1] == ["json", "citydata_ppltn", "1", "1"]
    assert request.method == "GET"
    return request.url.path.rsplit("/", 1)[1]


def _service(handler: Callable[[httpx2.Request], httpx2.Response]) -> SeoulCrowdService:
    provider = SeoulCityData(transport=httpx2.MockTransport(handler))
    return SeoulCrowdService(provider, now=lambda: _NOW)


def _unexpected(_: httpx2.Request) -> httpx2.Response:
    pytest.fail("공급원을 호출하면 안 됩니다.")


def _area_distance_and_depth_m(area: SeoulArea, lat: float, lng: float) -> tuple[float, float]:
    lat_scale, lng_scale = _lat_lng_scales(lat)
    measured = [_polygon_distance(polygon, lat, lng, lat_scale, lng_scale) for polygon in area.polygons]
    return min(dist for dist, _ in measured), max(depth for _, depth in measured)


@pytest.fixture(autouse=True)
def use_official_data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", _TEST_KEY)
    monkeypatch.setenv("CROWD_QUOTA_FILE", str(tmp_path / "crowd.json"))
    monkeypatch.delenv("CROWD_SEOUL_DAILY_LIMIT", raising=False)
    monkeypatch.delenv("CROWD_PROVIDER", raising=False)
    monkeypatch.setenv("FESTIVAL_DATA", "mock")
    monkeypatch.setattr(seoul_crowd_mapping, "_MAPPING_PATH", _OFFICIAL_MAPPING_PATH)
    seoul_crowd_mapping._load_mappings.cache_clear()
    official_catalog = load_catalog()
    monkeypatch.setattr(seoul_crowd, "load_catalog", lambda: official_catalog)
    yield
    seoul_crowd_mapping._load_mappings.cache_clear()


def test_boundary_review_threshold_is_25m() -> None:
    """경계 검토 기준 거리가 25.0m로 고정되어 있는지 확인한다."""
    assert BOUNDARY_REVIEW_DISTANCE_M == 25.0


def test_case_auto_approval_seoul_korean_dance_festival_namsan_park(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """자동 승인 대표 사례: 서울한국춤페스티벌 -> POI091 남산공원 (안쪽 깊이 약 61.8m > 25m)."""
    # TourAPI 원문 픽스처와 좌표·주소·장소 일치 확인
    tourapi_raw = json.loads(_TOURAPI_FIXTURE_PATH.read_text(encoding="utf-8"))["서울한국춤페스티벌"]
    assert float(tourapi_raw["detailCommon2"]["mapy"]) == _DANCE_LAT
    assert float(tourapi_raw["detailCommon2"]["mapx"]) == _DANCE_LNG
    assert tourapi_raw["detailCommon2"]["addr1"] == _DANCE_ADDRESS
    assert tourapi_raw["detailIntro2"]["eventplace"] == _DANCE_VENUE

    # ① 공식 구역 분류: POI091 남산공원 단독 자동 승인, 경계 검토 아님, 안쪽 깊이 > 25m
    catalog = load_catalog()
    classification = classify_areas(_DANCE_LAT, _DANCE_LNG, catalog.areas)
    assert [area.code for area in classification.auto_areas] == ["POI091"]
    assert classification.auto_areas[0].name == "남산공원"
    assert classification.near_boundary is False

    namsan = catalog.get("POI091")
    assert namsan is not None
    distance_m, depth_m = _area_distance_and_depth_m(namsan, _DANCE_LAT, _DANCE_LNG)
    assert distance_m == 0.0
    assert depth_m > BOUNDARY_REVIEW_DISTANCE_M
    assert depth_m == pytest.approx(61.8, abs=0.1)

    # ② 실제 매핑 파일(188건)에 이 축제가 없음(신규 축제)
    saved_mapping = json.loads(_OFFICIAL_MAPPING_PATH.read_text(encoding="utf-8"))
    assert all(entry["festival_id"] != _DANCE_FESTIVAL_ID for entry in saved_mapping["festivals"])

    festival = festivals[_BASE_FESTIVAL_ID].model_copy(
        update={
            "festival_id": _DANCE_FESTIVAL_ID,
            "region_code": "SEOUL",
            "lat": _DANCE_LAT,
            "lng": _DANCE_LNG,
            "address": _DANCE_ADDRESS,
            "venue_name": _DANCE_VENUE,
        }
    )
    assert seoul_crowd_mapping.approved_area_codes(festival) == set()
    assert seoul_crowd_mapping.needs_human_review(festival) is False

    # ③ get_crowd: 모의 공급원을 POI091로 정확히 1회 호출해 정상 응답 반환
    called_areas: list[str] = []

    def send(request: httpx2.Request) -> httpx2.Response:
        area_code = _request_area(request)
        called_areas.append(area_code)
        return httpx2.Response(200, json=_observed_body(area_code))

    monkeypatch.setattr(seoul_crowd, "find_festival", AsyncMock(return_value=festival))
    service = _service(send)
    response = asyncio.run(service.get_crowd(_DANCE_FESTIVAL_ID))

    assert response.status == "ok"
    assert response.is_mock is False
    assert response.unsupported_reason is None
    assert response.error is None
    assert [area.area_code for area in response.areas] == ["POI091"]
    assert response.areas[0].area_name == "남산공원"
    assert response.areas[0].relation_type == "contains"
    assert response.nearby_areas[0].area_code == "POI091"
    assert len(response.nearby_areas) <= 5
    assert response.nearby_areas[0].distance_m == 0.0
    assert response.nearby_areas[0].status == "ok"
    assert set(called_areas) == {area.area_code for area in response.nearby_areas}


def test_case_boundary_review_quad_hwayeom_hyehwa_station(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """경계 검토 대표 사례: 쿼드, 연극의 질문들：〈화염〉 -> POI054 혜화역 경계 19.8m(<=25m), 공급원 0회."""
    # ① 실제 매핑 파일 항목 검증
    saved_mapping = json.loads(_OFFICIAL_MAPPING_PATH.read_text(encoding="utf-8"))
    entry = next(
        item for item in saved_mapping["festivals"] if item["festival_id"] == _HWAYEOM_FESTIVAL_ID
    )
    assert entry["venue_name"] == _HWAYEOM_VENUE
    assert entry["lat"] == _HWAYEOM_LAT
    assert entry["lng"] == _HWAYEOM_LNG
    assert entry["decision"] == "review_required"
    assert entry["reasons"] == ["near_boundary"]
    assert len(entry["candidates"]) == 1
    candidate = entry["candidates"][0]
    assert candidate["area_code"] == "POI054"
    assert candidate["area_name"] == "혜화역"
    assert candidate["boundary_distance_m"] == 19.8
    assert candidate["boundary_distance_m"] <= BOUNDARY_REVIEW_DISTANCE_M
    assert candidate["approved"] is False

    # ② 공식 구역 분류: 자동 승인 없음, 경계 검토 True, POI054 안쪽 깊이 약 19.8m <= 25m
    catalog = load_catalog()
    classification = classify_areas(_HWAYEOM_LAT, _HWAYEOM_LNG, catalog.areas)
    assert classification.auto_areas == ()
    assert classification.near_boundary is True

    hyehwa = catalog.get("POI054")
    assert hyehwa is not None
    distance_m, depth_m = _area_distance_and_depth_m(hyehwa, _HWAYEOM_LAT, _HWAYEOM_LNG)
    assert distance_m == 0.0
    assert depth_m <= BOUNDARY_REVIEW_DISTANCE_M
    assert depth_m == pytest.approx(19.8, abs=0.1)

    # ③ get_crowd: unsupported / no_approved_mapping, 공급원 호출 0회, 할당량 파일 미생성
    festival = festivals[_BASE_FESTIVAL_ID].model_copy(
        update={
            "festival_id": entry["festival_id"],
            "region_code": entry["region_code"],
            "lat": entry["lat"],
            "lng": entry["lng"],
            "address": entry["address"],
            "venue_name": entry["venue_name"],
        }
    )
    assert seoul_crowd_mapping.approved_area_codes(festival) == set()
    monkeypatch.setattr(seoul_crowd, "find_festival", AsyncMock(return_value=festival))
    service = _service(_unexpected)
    response = asyncio.run(service.get_crowd(_HWAYEOM_FESTIVAL_ID))

    assert response.status == "unsupported"
    assert response.unsupported_reason == "no_approved_mapping"
    assert response.coverage.supported is True
    assert response.areas == []
    assert response.nearby_areas == []
    assert response.error is None
    assert not service._quota._path.exists()
