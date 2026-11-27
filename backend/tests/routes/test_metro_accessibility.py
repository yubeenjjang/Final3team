"""이동 편한 경로(route_preference=accessible) 승강기 판정·점수·정렬 시험."""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from api.data.build_seoul_metro_elevators import is_ground_elevator, summarize_rows
from api.main import app
from api.providers.route_base import ProviderResult, make_candidate
from api.services import metro_accessibility as ma
from api.services import real_routes
from tests.routes.test_p9_real_routes import Clock, FakeProvider, FakeQuota

_RETURN = "/api/v1/routes/return"
_TOKEN = "X-Route-Access-Token"
_BASE_BODY = {
    "request_id": "acc-test-0001",
    "festival_id": "fst_000001",
    "destination": {"lat": 37.56, "lng": 126.99},
}
_ACCESSIBILITY_KEYS = {
    "accessible_status",
    "elevator_status",
    "unverified_segments",
    "accessibility_score",
    "accessibility_reason",
}


def _subway_candidate(
    index: int,
    legs: list[dict[str, Any]],
    *,
    duration_min: int = 30,
    walk_m: int | None = 400,
    transfers: int = 0,
) -> dict[str, object]:
    return make_candidate(
        index,
        duration_min=duration_min,
        distance_m=5000,
        walk_m=walk_m,
        transfers=transfers,
        fare_krw=1550,
        legs=legs,
        service_running=True,
        bus_crowding={"status": "unverified", "reason": "테스트"},
    )


# ---------------------------------------------------------------------------
# 1. 원본 요약 규칙 & 저장 JSON 검증
# ---------------------------------------------------------------------------

def test_ground_elevator_rule_excludes_wheelchair_lift_and_underground_only() -> None:
    assert is_ground_elevator({
        "ELVTR_SE": "EV", "OPR_SEC": "B1-1F", "INSTL_PSTN": "7번 출입구",
        "ELVTR_NM": "충무로(4) 7번 출구측 외부#1", "USE_YN": "사용가능",
    }) is True
    assert is_ground_elevator({
        "ELVTR_SE": "EV", "OPR_SEC": "1F-2F", "INSTL_PSTN": "왕십리 방면3-3",
        "ELVTR_NM": "한양대 내부#1", "USE_YN": "사용가능",
    }) is True
    # 휠체어리프트(WL), 에스컬레이터(ES), 지하층 전용(B2-B1) 제외
    assert is_ground_elevator({
        "ELVTR_SE": "WL", "OPR_SEC": "B1-1F", "INSTL_PSTN": "1번 출입구",
        "ELVTR_NM": "휠체어리프트", "USE_YN": "사용가능",
    }) is False
    assert is_ground_elevator({
        "ELVTR_SE": "ES", "OPR_SEC": "B1-1F", "INSTL_PSTN": "1번 출입구",
        "ELVTR_NM": "에스컬레이터", "USE_YN": "사용가능",
    }) is False
    assert is_ground_elevator({
        "ELVTR_SE": "EV", "OPR_SEC": "B2-B1", "INSTL_PSTN": "승강장",
        "ELVTR_NM": "내부1", "USE_YN": "사용가능",
    }) is False
    # 내부 환승통로 전용 EV 제외
    assert is_ground_elevator({
        "ELVTR_SE": "EV", "OPR_SEC": "B1-1F", "INSTL_PSTN": "환승통로(서빙고 방면1-4)",
        "ELVTR_NM": "이촌(4) 경의선-4호선 내부엘리베이터 3호기", "USE_YN": "사용가능",
    }) is False


def test_saved_catalog_matches_reference_facts() -> None:
    catalog = ma.get_elevator_catalog()
    assert catalog.station_count == 274

    # 충무로 4호선 7번 출입구 사용가능
    chungmuro = ma.match_seoul_metro_station("충무로", "수도권4호선", catalog=catalog)
    assert chungmuro is not None
    assert chungmuro.status == "available"
    assert "7번 출입구" in chungmuro.exits

    # 지상 엘리베이터 전부 보수중 4곳
    for station, line in [
        ("연신내", "6호선"),
        ("연신내", "3호선"),
        ("우장산", "5호선"),
        ("망원", "6호선"),
        ("한강진", "6호선"),
    ]:
        matched = ma.match_seoul_metro_station(station, line, catalog=catalog)
        assert matched is not None
        assert matched.status == "maintenance", f"{station}({line}) expected maintenance"
        assert matched.exits == ()
        assert len(matched.maintenance_exits) >= 1

    # 지상 엘리베이터 없는 역 대표 사례
    for station, line in [
        ("여의도", "5호선"),
        ("강남구청", "7호선"),
        ("효창공원앞", "6호선"),
        ("보문", "6호선"),
    ]:
        matched = ma.match_seoul_metro_station(station, line, catalog=catalog)
        assert matched is not None
        assert matched.status == "none", f"{station}({line}) expected none"
        assert matched.exits == ()


# ---------------------------------------------------------------------------
# 2. 역 이름 맞추기(공개 함수)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("station", "line", "expected_station", "expected_line"), [
    ("시청", "수도권1호선", "시청", "1호선"),
    ("시청", "수도권 2호선", "시청", "2호선"),
    ("시청역", "2호선", "시청", "2호선"),
    ("서울역", "수도권4호선", "서울역", "4호선"),
    ("서울역(1)", "1호선", "서울역", "1호선"),
    ("건대입구", "수도권7호선", "건대입구", "7호선"),
    ("자양(뚝섬한강공원)", "7호선", "자양", "7호선"),
    ("충무로", "수도권3호선", "충무로", "3호선"),
])
def test_match_seoul_metro_station_normalizes_name_and_line(
    station: str, line: str, expected_station: str, expected_line: str,
) -> None:
    matched = ma.match_seoul_metro_station(station, line)
    assert matched is not None
    assert matched.station == expected_station
    assert matched.line == expected_line
    assert matched.status == "available"


@pytest.mark.parametrize(("station", "line"), [
    ("선릉", "수인분당선"),
    ("강남", "신분당선"),
    ("공덕", "경의중앙선"),
    ("여의도", "수도권9호선"),
    ("서울역", "공항철도"),
    ("인천시청", "인천1호선"),
    ("수원", "수도권1호선"),
    ("없는역", "수도권2호선"),
])
def test_match_seoul_metro_station_returns_none_for_non_seoul_metro(station: str, line: str) -> None:
    assert ma.match_seoul_metro_station(station, line) is None


# ---------------------------------------------------------------------------
# 3. 후보 판정 4상태 + 지하철 없음 + 문구 원칙
# ---------------------------------------------------------------------------

def test_evaluate_candidate_four_statuses_and_no_subway() -> None:
    # verified: 시청(1) → 서울역 환승(1→4) → 충무로(4)
    verified = ma.evaluate_candidate_accessibility(_subway_candidate(
        1,
        [
            {"mode": "walk", "duration_min": 5},
            {"mode": "subway", "line": "수도권1호선", "stops": [{"name": "시청"}, {"name": "서울역"}]},
            {"mode": "subway", "line": "수도권4호선", "stops": [{"name": "서울역"}, {"name": "충무로"}]},
            {"mode": "walk", "duration_min": 5},
        ],
        transfers=1,
        walk_m=420,
    ))
    assert verified["accessible_status"] == "verified"
    assert _ACCESSIBILITY_KEYS <= set(verified)
    roles = [(item["station"], item["line"], item["role"], item["status"]) for item in verified["elevator_status"]]
    assert roles == [
        ("시청", "1호선", "board", "available"),
        ("서울역", "1호선", "transfer", "available"),
        ("서울역", "4호선", "transfer", "available"),
        ("충무로", "4호선", "alight", "available"),
    ]
    assert "7번 출입구" in verified["elevator_status"][-1]["exits"]
    assert verified["unverified_segments"] == [
        {"type": "walk_slope_stairs", "reason": "도보 구간의 계단·경사 정보는 확인되지 않았어요."},
    ]
    assert "이동 편의 정보가 확인된 경로예요" in verified["accessibility_reason"]
    assert "휠체어 가능" not in verified["accessibility_reason"]

    # partially_verified: 2호선 선릉(확인) + 수인분당선 선정릉(확인 불가)
    partial = ma.evaluate_candidate_accessibility(_subway_candidate(
        2,
        [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "line": "수도권2호선", "stops": [{"name": "삼성"}, {"name": "선릉"}]},
            {"mode": "subway", "line": "수인분당선", "stops": [{"name": "선릉"}, {"name": "선정릉"}]},
            {"mode": "walk", "duration_min": 4},
        ],
        transfers=1,
        walk_m=420,
    ))
    assert partial["accessible_status"] == "partially_verified"
    assert any(item["status"] == "unknown" for item in partial["elevator_status"])
    assert any(seg["type"] == "subway_station" for seg in partial["unverified_segments"])

    # unverified: 수인분당선 단독
    unverified = ma.evaluate_candidate_accessibility(_subway_candidate(
        3,
        [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "line": "수인분당선", "stops": [{"name": "왕십리"}, {"name": "선릉"}]},
            {"mode": "walk", "duration_min": 4},
        ],
        transfers=0,
        walk_m=420,
    ))
    assert unverified["accessible_status"] == "unverified"
    assert all(item["status"] == "unknown" for item in unverified["elevator_status"])

    # blocked (보수중): 망원역
    blocked_maint = ma.evaluate_candidate_accessibility(_subway_candidate(
        4,
        [
            {"mode": "walk", "duration_min": 3},
            {"mode": "subway", "line": "수도권6호선", "stops": [{"name": "합정"}, {"name": "망원"}]},
            {"mode": "walk", "duration_min": 3},
        ],
        transfers=0,
        walk_m=200,
    ))
    assert blocked_maint["accessible_status"] == "blocked"
    assert "망원역" in blocked_maint["accessibility_reason"]
    assert "점검" in blocked_maint["accessibility_reason"]

    # blocked (지상 엘리베이터 없음): 여의도 5호선
    blocked_none = ma.evaluate_candidate_accessibility(_subway_candidate(
        5,
        [
            {"mode": "walk", "duration_min": 3},
            {"mode": "subway", "line": "수도권5호선", "stops": [{"name": "공덕"}, {"name": "여의도"}]},
            {"mode": "walk", "duration_min": 3},
        ],
        transfers=0,
        walk_m=200,
    ))
    assert blocked_none["accessible_status"] == "blocked"
    assert "여의도역" in blocked_none["accessibility_reason"]
    assert "지상 엘리베이터가 없어요" in blocked_none["accessibility_reason"]

    # 버스만 후보: 지하철 없음 → partially_verified + 도보·환승 점수
    bus_only = ma.evaluate_candidate_accessibility(_subway_candidate(
        6,
        [
            {"mode": "walk", "duration_min": 4},
            {"mode": "bus", "line": "753", "stops": [{"name": "정류장A"}, {"name": "정류장B"}]},
            {"mode": "walk", "duration_min": 4},
        ],
        transfers=0,
        walk_m=300,
    ))
    assert bus_only["accessible_status"] == "partially_verified"
    assert bus_only["elevator_status"] == []
    assert any(seg["type"] == "no_subway_segment" for seg in bus_only["unverified_segments"])
    assert any(seg["type"] == "walk_slope_stairs" for seg in bus_only["unverified_segments"])

    # 점수 서열: 같은 조건이면 verified > partially_verified > unverified > blocked
    assert verified["accessibility_score"] > partial["accessibility_score"]
    assert partial["accessibility_score"] > unverified["accessibility_score"] - 15  # transfers=1 vs 0 차이 고려
    assert unverified["accessibility_score"] > blocked_maint["accessibility_score"]
    assert 0 <= blocked_maint["accessibility_score"] <= ma.BLOCKED_MAX_SCORE


# ---------------------------------------------------------------------------
# 4. 정렬 규칙: accessible일 때만 blocked 맨 뒤 + 점수 내림차순, 다른 preference 불변
# ---------------------------------------------------------------------------

def test_accessible_ranking_puts_blocked_last_and_keeps_other_preferences_unchanged() -> None:
    # c1: 가장 빠르지만 망원역 보수중(blocked)
    c1 = _subway_candidate(
        1,
        [{"mode": "subway", "line": "수도권6호선", "stops": [{"name": "합정"}, {"name": "망원"}]}],
        duration_min=15, walk_m=150, transfers=0,
    )
    # c2: 느리지만 전 역 사용가능(verified) + 직통
    c2 = _subway_candidate(
        2,
        [{"mode": "subway", "line": "수도권4호선", "stops": [{"name": "서울역"}, {"name": "충무로"}]}],
        duration_min=28, walk_m=300, transfers=0,
    )
    # c3: 수인분당선 확인 불가(unverified)
    c3 = _subway_candidate(
        3,
        [{"mode": "subway", "line": "수인분당선", "stops": [{"name": "왕십리"}, {"name": "선릉"}]}],
        duration_min=20, walk_m=250, transfers=0,
    )
    candidates = [c1, c2, c3]

    acc_ranked = real_routes._rank_candidates(candidates, "accessible")
    assert [c["candidate_id"] for c in acc_ranked] == ["c2", "c3", "c1"]
    assert acc_ranked[-1]["accessible_status"] == "blocked"

    # 다른 preference는 기존 정렬 그대로 유지 (fastest·less_crowded: duration 15 < 20 < 28)
    for pref in ("fastest", "less_crowded"):
        ranked = real_routes._rank_candidates(candidates, pref)
        assert [c["candidate_id"] for c in ranked] == ["c1", "c3", "c2"]
        # 칸 5개는 모든 preference에서 붙는다
        assert all(_ACCESSIBILITY_KEYS <= set(c) for c in ranked)

    min_walk_ranked = real_routes._rank_candidates(candidates, "min_walk")
    assert [c["candidate_id"] for c in min_walk_ranked] == ["c1", "c3", "c2"]


def test_accessible_ranking_tie_breaks_by_transfers_walk_duration() -> None:
    # 둘 다 동일 점수 조건(지하철 없음, transfers=1, walk_m=300) → duration_min 오름차순
    a = _subway_candidate(1, [{"mode": "bus", "line": "100"}], duration_min=35, walk_m=300, transfers=1)
    b = _subway_candidate(2, [{"mode": "bus", "line": "100"}], duration_min=25, walk_m=300, transfers=1)
    ranked = real_routes._rank_candidates([a, b], "accessible")
    assert [c["candidate_id"] for c in ranked] == ["c2", "c1"]


# ---------------------------------------------------------------------------
# 5. 모의 응답 & 실제 응답(notices 출처 + 저장된 예전 결과 호환)
# ---------------------------------------------------------------------------

def test_mock_route_includes_verified_and_blocked_candidates_and_notices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    with TestClient(app) as client:
        response = client.post(
            _RETURN,
            headers={"X-Mock-Scenario": "sync_ready"},
            json={**_BASE_BODY, "request_id": "mock-acc-0001", "route_preference": "accessible"},
        )
    assert response.status_code == 200
    body = response.json()
    candidates = body["route_candidates"]
    assert len(candidates) == 2
    assert all(_ACCESSIBILITY_KEYS <= set(c) for c in candidates)
    assert candidates[0]["accessible_status"] == "verified"
    assert candidates[1]["accessible_status"] == "blocked"
    assert "7번 출입구" in candidates[0]["elevator_status"][-1]["exits"]
    assert "망원역" in candidates[1]["accessibility_reason"]
    assert ma.ACCESSIBILITY_SOURCE_NOTICE in body["notices"]
    assert ma.BLOCKED_CANDIDATE_NOTICE in body["notices"]


def test_legacy_stored_candidates_without_accessibility_fields_are_computed_on_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROUTE_KEY_SECRET", "TEST_KEY_DO_NOT_USE")
    clock = Clock()
    legacy_candidates = [
        {
            "candidate_id": "c1",
            "duration_min": 20,
            "transfers": 0,
            "walk_m": 200,
            "legs": [{"mode": "subway", "line": "수도권6호선", "stops": [{"name": "합정"}, {"name": "망원"}]}],
        },
        {
            "candidate_id": "c2",
            "duration_min": 30,
            "transfers": 0,
            "walk_m": 400,
            "legs": [{"mode": "subway", "line": "수도권4호선", "stops": [{"name": "서울역"}, {"name": "충무로"}]}],
        },
    ]
    request = {
        "status": "ready", "completed_at": clock.now, "started_at": clock.now, "submitted_at": clock.now,
        "error_detail": None, "festival_id": "fst_000001", "festival_lat": 37.5, "festival_lng": 126.9,
        "origin_type": "festival", "destination_type": "place", "travel_mode": "transit",
        "route_preference": "accessible", "region_code": "SEOUL", "constraints": {},
    }
    result = {"candidates": legacy_candidates, "queried_at": clock.now, "purged_at": None, "evidence": {}}
    store = SimpleNamespace(lookup=lambda *_: (request, result))
    service = real_routes.RealRouteService(now=lambda: clock.now, store=store)

    response = asyncio.run(service.get_route_response("return", "rr_LEGACY01", "synthetic-token"))
    assert [c["candidate_id"] for c in response["route_candidates"]] == ["c2", "c1"]
    assert response["route_candidates"][0]["accessible_status"] == "verified"
    assert response["route_candidates"][1]["accessible_status"] == "blocked"
    assert ma.ACCESSIBILITY_SOURCE_NOTICE in response["notices"]
    # 원본 저장 dict는 변형하지 않는다
    assert all("accessible_status" not in item for item in legacy_candidates)


# ---------------------------------------------------------------------------
# 6. 실시간 API 호출(MockTransport), 1시간 캐시, 실패 폴백, 키 마스킹
# ---------------------------------------------------------------------------

def test_live_refresh_caches_one_hour_falls_back_on_error_and_redacts_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "SUPER_SECRET_SEOUL_KEY_999"
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if "/1/1000/" in request.url.path:
            rows = [{
                "STN_CD": "0423", "STN_NM": "충무로(4)", "ELVTR_NM": "충무로 7번 외부#1",
                "OPR_SEC": "B1-1F", "INSTL_PSTN": "7번 출입구", "USE_YN": "보수중", "ELVTR_SE": "EV",
            }]
            return httpx2.Response(200, json={
                "SeoulMetroFaciInfo": {
                    "list_total_count": 1,
                    "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상"},
                    "row": rows,
                },
            })
        return httpx2.Response(500)

    monkeypatch.setenv("METRO_ELEVATOR_LIVE", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", secret_key)

    now = [1000.0]
    manager = ma._CatalogManager()
    transport = httpx2.MockTransport(handler)

    # 1차 호출: 실시간 조회 → 충무로가 보수중으로 반영
    cat1 = manager.get(transport=transport, clock=lambda: now[0])
    assert len(calls) == 1
    assert cat1.match("충무로", "4호선").status == "maintenance"

    # 1시간 미만(3599초 경과): 캐시 히트(네트워크 호출 없음)
    now[0] += 3599.0
    cat2 = manager.get(transport=transport, clock=lambda: now[0])
    assert cat2 is cat1
    assert len(calls) == 1

    # 실패 시 키 마스킹 + 저장 파일 폴백
    def failing_handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"failed url with {secret_key}")

    manager_fail = ma._CatalogManager()
    with caplog.at_level(logging.WARNING):
        fallback_cat = manager_fail.get(transport=httpx2.MockTransport(failing_handler), clock=lambda: now[0])

    assert fallback_cat.match("충무로", "4호선").status == "available"
    assert secret_key not in caplog.text


def test_real_route_http_accessible_attaches_fields_and_source_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_STORE", "memory")
    monkeypatch.setenv("ROUTE_KEY_SECRET", "TEST_KEY_DO_NOT_USE")
    clock = Clock()

    class MultiProvider(FakeProvider):
        def query(self, query):
            c1 = _subway_candidate(
                1,
                [{"mode": "subway", "line": "수도권6호선", "stops": [{"name": "합정"}, {"name": "망원"}]}],
                duration_min=18, walk_m=200, transfers=0,
            )
            c2 = _subway_candidate(
                2,
                [{"mode": "subway", "line": "수도권4호선", "stops": [{"name": "서울역"}, {"name": "충무로"}]}],
                duration_min=26, walk_m=300, transfers=0,
            )
            return ProviderResult("tmap", "primary", self.clock.now.isoformat(), [c1, c2], [])

    tmap = MultiProvider("tmap", clock)
    kakao = FakeProvider("kakao", clock)
    service = real_routes.RealRouteService(
        tmap=lambda: tmap, kakao=lambda: kakao, quota=FakeQuota(), now=lambda: clock.now,
    )
    monkeypatch.setattr(real_routes, "get_service", lambda: service)

    with TestClient(app) as client:
        res = client.post(_RETURN, json={**_BASE_BODY, "route_preference": "accessible"})
    assert res.status_code == 200
    body = res.json()
    assert [c["candidate_id"] for c in body["route_candidates"]] == ["c2", "c1"]
    assert body["route_candidates"][0]["accessible_status"] == "verified"
    assert body["route_candidates"][1]["accessible_status"] == "blocked"
    assert ma.ACCESSIBILITY_SOURCE_NOTICE in body["notices"]
    assert ma.BLOCKED_CANDIDATE_NOTICE in body["notices"]
