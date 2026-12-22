"""이동 편한 경로(route_preference=accessible) 승강기 판정·점수·정렬 시험."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from api.data.build_kric_station_elevators import platform_directions, summarize_stations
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
_ELEVATOR_STATUS_KEYS = {"station", "line", "role", "status", "exits", "maintenance_exits"}


def _subway_leg(line: str, *stations: str, provider: str = "kakao") -> dict[str, Any]:
    stops = [{"name": name} for name in stations]
    if provider == "tmap":
        for index, stop in enumerate(stops):
            stop.update(id=f"test-{index}", lat=37.5, lng=127.0)
    return {"mode": "subway", "line": line, "stops": stops}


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


def test_seoul_builder_keeps_internal_transfer_and_direction_labels() -> None:
    row = {
        "STN_CD": "0430", "STN_NM": "이촌(4)", "ELVTR_SE": "EV", "OPR_SEC": "B1-1F",
        "INSTL_PSTN": "환승통로(서빙 고(경의중앙선) 방면1-4 동작 방면3-3)",
        "ELVTR_NM": "이촌 경의선-4호선 내부엘리베이터", "USE_YN": "보수중",
    }
    station, = summarize_rows([row, {**row, "ELVTR_SE": "ES"}])["stations"]
    assert station["elevators"] == []
    assert station["platform_elevators"] == [{
        "position": row["INSTL_PSTN"], "section": "B1-1F",
        "directions": ["서빙고", "동작"], "use_yn": "보수중", "available": False,
    }]


def test_kric_builder_separates_elevated_platform_from_entrance_and_skips_unsuccessful_rows() -> None:
    row = {
        "grndDvNmFr": "지상", "runStinFlorFr": 1, "grndDvNmTo": "지상", "runStinFlorTo": 2,
        "exitNo": None, "dtlLoc": "(1F)맞이방에서(2F)서울숲역방향승강장2-2",
    }
    station = {
        "railOprIsttCd": "KR", "railOprIsttNm": "한국철도공사", "lnCd": "K1",
        "lnNm": "수인분당", "stinCd": "K214", "stinNm": "압구정로데오", "result_code": "00",
        "elevators": [row, {**row, "exitNo": "2", "dtlLoc": "2번출입구옆"}],
    }
    summary = summarize_stations({
        "stations": [station, {**station, "stinCd": "K215", "result_code": "03"}],
        "fetched_at": "2026-12-21T12:28:53+0900",
        "station_code_file": "역코드.xlsx",
    }, {"서울숲"})
    saved, = summary["stations"]
    assert saved["elevators"] == [{"exit": "2번 출입구", "section": "1F-2F", "use_yn": "", "available": True}]
    assert saved["platform_elevators"] == [{
        "position": row["dtlLoc"], "section": "1F-2F",
        "directions": ["서울숲"], "use_yn": "", "available": True,
    }]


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

@pytest.mark.parametrize(("station", "line", "other_lines"), [
    ("도곡", "3호선", "수인분당선"),
    ("김포공항", "5호선", "9호선, 공항철도, 김포골드라인, 서해선"),
    ("여의도", "5호선", "9호선"),
    ("효창공원앞", "6호선", "경의중앙선"),
    ("강남구청", "7호선", "수인분당선"),
    ("보문", "6호선", "우이신설선"),
])
def test_shared_station_without_elevator_is_unverified(station, line, other_lines):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(
        1, [{"mode": "subway", "line": line, "stops": [{"name": f"{station}역"}]}],
    ))
    assert result["accessible_status"] == "unverified"
    assert result["elevator_status"] == [{
        "station": station, "line": line, "role": "board", "status": "unknown", "exits": [], "maintenance_exits": [],
    }]
    assert result["unverified_segments"][1] == {
        "type": "subway_station",
        "reason": f"{station}역은 다른 운영사 노선({other_lines})과 같이 쓰는 역이라 지상 엘리베이터를 확인하지 못했어요.",
    }


@pytest.mark.parametrize(("line", "stops", "board_status", "alight_status", "candidate_status"), [
    ("5호선", ("공덕", "마포", "여의나루", "여의도"), "available", "unknown", "partially_verified"),
    ("6호선", ("합정", "망원", "연신내"), "available", "maintenance", "blocked"),
    ("2호선", ("신답", "용답"), "unknown", "none", "blocked"),
    ("2호선", ("신도림", "도림천"), "unknown", "none", "blocked"),
    ("4호선", ("미아", "미아사거리"), "available", "none", "blocked"),
    ("5호선", ("목동", "신정"), "maintenance", "none", "blocked"),
    ("5호선", ("강동", "길동"), "unknown", "none", "blocked"),
    ("8호선", ("단대오거리", "신흥"), "available", "none", "blocked"),
])
def test_station_status_combines_with_alight_status(line, stops, board_status, alight_status, candidate_status):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [_subway_leg(line, *stops)]))
    assert [entry["status"] for entry in result["elevator_status"]] == [board_status, alight_status]
    assert result["accessible_status"] == candidate_status


@pytest.mark.parametrize(("alight", "exits", "description"), [
    ("강변", ["1번 출입구"], "강변역 1번 출입구"),
    ("강변", ["구의 방면4-2", "1번 출구"], "강변역 1번 출구"),
    ("강변", ["구의 방면   4-2"], "강변역 승강장 구의 방면 4-2 쪽 엘리베이터"),
    ("광화문", ["서대문 방면1-1, 종로3가 방면8-4"], "광화문역 승강장 서대문 방면 1-1 쪽 엘리베이터"),
    ("몽촌토성", ["대합실(B1, 4번 출입구 화장실 앞)"], "몽촌토성역 엘리베이터 위치: 대합실(B1, 4번 출입구 화장실 앞)"),
])
def test_alight_reason_formats_location_without_changing_exits(alight, exits, description):
    catalog = ma.MetroElevatorCatalog({"stations": [
        {"station": "승차", "line": "2호선", "elevators": [{"exit": "2번 출입구", "available": True}],
         "platform_elevators": [{"directions": [alight], "available": True}]},
        {"station": alight, "line": "2호선", "elevators": [{"exit": value, "available": True} for value in exits],
         "platform_elevators": [{"directions": ["다음"], "available": True}]},
    ]})
    result = ma.evaluate_candidate_accessibility(_subway_candidate(
        1, [{"mode": "subway", "line": "2호선", "stops": [{"name": "승차"}, {"name": alight}]}],
    ), catalog=catalog)
    assert result["elevator_status"][-1]["exits"] == exits
    assert result["accessibility_reason"].endswith(f" · {description}")


def test_evaluate_candidate_four_statuses_and_no_subway() -> None:
    # verified: 시청(1) → 서울역 환승(1→4) → 충무로(4)
    verified = ma.evaluate_candidate_accessibility(_subway_candidate(
        1,
        [
            {"mode": "walk", "duration_min": 5},
            {"mode": "subway", "line": "수도권1호선", "stops": [{"name": "시청"}, {"name": "서울역"}]},
            _subway_leg("수도권4호선", "서울역", "회현", "명동", "충무로"),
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

    # partially_verified: 선릉 2호선 환승 승강장 미확인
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

    # unverified: 저장된 자료에 없는 부산2호선
    unverified = ma.evaluate_candidate_accessibility(_subway_candidate(
        3,
        [
            {"mode": "walk", "duration_min": 4},
            _subway_leg("부산2호선", "광안", "수영"),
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

    # blocked (지상 엘리베이터 없음): 신정 5호선
    blocked_none = ma.evaluate_candidate_accessibility(_subway_candidate(
        5,
        [
            {"mode": "walk", "duration_min": 3},
            {"mode": "subway", "line": "수도권5호선", "stops": [{"name": "목동"}, {"name": "신정"}]},
            {"mode": "walk", "duration_min": 3},
        ],
        transfers=0,
        walk_m=200,
    ))
    assert blocked_none["accessible_status"] == "blocked"
    assert "신정역" in blocked_none["accessibility_reason"]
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


@pytest.mark.parametrize("provider", ["tmap", "kakao"])
@pytest.mark.parametrize(("board_directions", "alight_directions", "available", "expected", "reason"), [
    ([["가운데"]], [["다음"]], True, ["available", "available"], "지상 연결과 이용 승강장"),
    ([["반대"]], [["가운데"]], True, ["unknown", "unknown"], "승강장 방향의 엘리베이터 기록"),
    ([["가운데", "반대"]], [["가운데", "다음"]], True, ["available", "available"], "지상 연결과 이용 승강장"),
    ([[]], [[]], True, ["unknown", "unknown"], "승강장 방향의 엘리베이터 기록"),
    ([], [], True, ["unknown", "unknown"], "역 안 엘리베이터 기록이 없어"),
    ([["가운데"]], [["다음"]], False, ["maintenance", "maintenance"], "승강장 엘리베이터가 점검 중"),
])
def test_platform_direction_for_each_provider_shape(
    provider, board_directions, alight_directions, available, expected, reason,
):
    catalog = ma.MetroElevatorCatalog({"stations": [
        {
            "station": name, "line": "2호선", "elevators": [{"exit": "1번 출입구", "available": True}],
            "platform_elevators": [{"directions": direction, "available": available} for direction in directions],
        }
        for name, directions in (("출발", board_directions), ("도착", alight_directions))
    ]})
    candidate = _subway_candidate(1, [_subway_leg("2호선", "출발", "가운데역", "도착", provider=provider)])
    result = ma.evaluate_candidate_accessibility(candidate, catalog=catalog)
    assert set(result) - set(candidate) == _ACCESSIBILITY_KEYS
    assert all(set(entry) == _ELEVATOR_STATUS_KEYS for entry in result["elevator_status"])
    assert [entry["status"] for entry in result["elevator_status"]] == expected
    assert reason in result["accessibility_reason"]


def test_missing_neighbor_is_unknown_even_with_undirected_platform() -> None:
    catalog = ma.MetroElevatorCatalog({"stations": [{
        "station": "출발", "line": "2호선", "elevators": [{"available": True}],
        "platform_elevators": [{"directions": [], "available": True}],
    }]})
    candidate = _subway_candidate(1, [{
        "mode": "subway", "line": "2호선", "stops": [{"name": "출발"}, {}, {"name": "도착"}],
    }])
    result = ma.evaluate_candidate_accessibility(candidate, catalog=catalog)
    assert result["elevator_status"][0]["status"] == "unknown"
    assert "승강장 방향을 확인하지 못했어요" in result["accessibility_reason"]


@pytest.mark.parametrize(("same_station", "second_platform", "expected"), [
    (True, ["도착"], [("transfer", "available"), ("transfer", "available")]),
    (True, ["반대"], [("transfer", "available"), ("transfer", "unknown")]),
    (False, ["도착"], [("alight", "none"), ("board", "none")]),
])
def test_transfer_checks_both_lines_and_only_skips_ground_at_same_station(same_station, second_platform, expected):
    next_station = "시청" if same_station else "다른역"
    catalog = ma.MetroElevatorCatalog({"stations": [
        {"station": "출발", "line": "1호선", "elevators": [{"available": True}],
         "platform_elevators": [{"directions": ["시청"], "available": True}]},
        {"station": "시청", "line": "1호선", "elevators": [],
         "platform_elevators": [{"directions": ["출발", "다음"], "available": True}]},
        {"station": next_station, "line": "2호선", "elevators": [],
         "platform_elevators": [{"directions": second_platform, "available": True}]},
        {"station": "도착", "line": "2호선", "elevators": [{"available": True}],
         "platform_elevators": [{"directions": ["다음"], "available": True}]},
    ]})
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("1호선", "출발", "시청"),
        {"mode": "walk"},
        _subway_leg("2호선", next_station, "도착"),
    ]), catalog=catalog)
    assert [(entry["role"], entry["status"]) for entry in result["elevator_status"][1:3]] == expected


@pytest.mark.parametrize("provider", ["tmap", "kakao"])
@pytest.mark.parametrize(("line", "stations", "expected"), [
    ("수도권9호선", ("염창", "등촌"), ["available", "available"]),
    ("신분당선", ("강남", "양재"), ["available", "available"]),
    ("수도권1호선", ("대방", "노량진"), ["unknown", "unknown"]),
    ("코레일 1호선", ("대방", "노량진"), ["unknown", "unknown"]),
])
def test_kric_snapshot_supplies_other_operators(provider, line, stations, expected):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(
        1, [_subway_leg(line, *stations, provider=provider)],
    ))
    assert [entry["status"] for entry in result["elevator_status"]] == expected
    assert "설치 정보 기준(가동 여부 미확인)" in result["accessibility_reason"]
    if expected[-1] == "unknown":
        assert any(
            "노량진역은 역 안 엘리베이터 기록이 없어" in segment["reason"]
            for segment in result["unverified_segments"]
        )


@pytest.mark.parametrize(("station", "position", "direction", "opposite"), [
    ("중앙", "(1층)1번출입구옆(2층)한대앞역방향승강장4-3출입문앞", "한대앞", "고잔"),
    ("고잔", "(2F)중앙역방향5-3출입문앞(1F)고객맞이방화장실옆", "중앙", "초지"),
    ("고잔", "(2F)초지 방면 6-2 출입문앞(1F)고객맞이방화장실옆", "초지", "중앙"),
    ("초지", "(2F)안산역방향승강장5-4출입문앞(1F)맞이방통로고잔역방향", "안산", "고잔"),
])
def test_kric_direct_elevator_serves_only_its_platform_direction(station, position, direction, opposite):
    summary = summarize_stations({
        "stations": [{
            "railOprIsttCd": "KR", "railOprIsttNm": "한국철도공사", "lnCd": "4", "lnNm": "4호선",
            "stinCd": "1", "stinNm": station, "result_code": "00",
            "elevators": [{
                "grndDvNmFr": "지상", "runStinFlorFr": 1, "grndDvNmTo": "지상", "runStinFlorTo": 2,
                "exitNo": "1", "dtlLoc": position,
            }],
        }],
        "fetched_at": "2026-12-21T12:28:53+0900",
        "station_code_file": "역코드.xlsx",
    }, {direction, opposite})
    saved, = summary["stations"]
    ground, = saved["elevators"]
    platform, = saved["platform_elevators"]
    assert ground["exit"] == "1번 출입구"
    assert ground["section"] == platform["section"] == "1F-2F"
    assert platform["directions"] == [direction]

    catalog = ma.MetroElevatorCatalog({"stations": []}, kric_summary=summary)
    for neighbor, expected in ((direction, "available"), (opposite, "unknown")):
        candidate = _subway_candidate(1, [_subway_leg("4호선", station, f"{neighbor}역", provider="kakao")])
        result = ma.evaluate_candidate_accessibility(candidate, catalog=catalog)
        assert result["elevator_status"][0]["status"] == expected
        if expected == "unknown":
            assert "승강장 방향의 엘리베이터 기록" in result["accessibility_reason"]


@pytest.mark.parametrize(("station", "neighbor"), [("중앙", "고잔"), ("고잔", "중앙"), ("초지", "안산")])
def test_kric_snapshot_confirms_ansan_boarding_platforms(station, neighbor):
    candidate = _subway_candidate(1, [_subway_leg("4호선", station, neighbor, provider="kakao")])
    assert ma.evaluate_candidate_accessibility(candidate)["elevator_status"][0]["status"] == "available"


@pytest.mark.parametrize(("position", "expected"), [
    ("(2F)구일방향표내는곳내부(1F)상행승강장5-2", ["구일"]),
    ("(2F)오류동방향표내는곳내부(1F)하행승강장6-2", ["오류동"]),
    ("(2F)구일방향표내는곳내부(1F)7호선상행승강장5-2", []),
    ("(2F)구일방향환승통로(1F)상행승강장5-2", []),
    ("(2F)구일방향표내는곳내부(1F)오류동방향승강장6-2", ["오류동"]),
    ("(1F)상행승강장8-1(2F)인천방면게이트", []),
])
def test_kric_platform_direction_across_floor_labels(position, expected):
    assert platform_directions(position, "1호선", {"구일", "오류동", "인천"}) == expected


@pytest.mark.parametrize("neighbor", ["구일", "오류동"])
def test_kric_snapshot_confirms_gaebong_boarding_platform(neighbor):
    candidate = _subway_candidate(1, [_subway_leg("코레일 1호선", "개봉", neighbor, provider="kakao")])
    assert ma.evaluate_candidate_accessibility(candidate)["elevator_status"][0]["status"] == "available"


def test_sadang_boarding_with_only_the_opposite_platform_record_is_unknown() -> None:
    candidate = _subway_candidate(1, [_subway_leg("2호선", "사당", "낙성대", provider="kakao")])
    result = ma.evaluate_candidate_accessibility(candidate)
    assert result["elevator_status"][0]["status"] == "unknown"
    assert "사당역에서 이용할 승강장 방향의 엘리베이터 기록" in result["accessibility_reason"]


@pytest.mark.parametrize("provider", ["tmap", "kakao"])
def test_yaksu_line_6_transfer_corridor_does_not_cover_cheonggu_platform(provider):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("수도권6호선", "약수", "청구", provider=provider),
    ]))
    assert result["elevator_status"][0]["status"] == "maintenance"
    assert result["accessible_status"] == "blocked"


@pytest.mark.parametrize("neighbor", ["당곡", "서원"])
def test_sillim_island_platform_serves_both_directions(neighbor):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("신림선", "신림", neighbor),
    ]))
    assert result["elevator_status"][0]["status"] == "available"


def test_kric_builder_uses_both_nonhyeon_directions_from_its_own_platform() -> None:
    positions = [
        "(B2)학동방향대합실(B4)신분당선신사/신논현방향승강장상선4-2,하선3-3출입문앞",
        "(B3)7호선학동방향승강장(B4)신분당선신사/신논현방향승강장상선1-2,하선6-3출입문앞",
        "(B2)신사방향대합실(B3)학동방향환승통로",
    ]
    summary = summarize_stations({
        "stations": [{
            "railOprIsttCd": "DX", "railOprIsttNm": "신분당선", "lnCd": "D", "lnNm": "신분당",
            "stinCd": "D005", "stinNm": "논현", "result_code": "00",
            "elevators": [
                {
                    "grndDvNmFr": "지하", "runStinFlorFr": 2, "grndDvNmTo": "지하", "runStinFlorTo": 4,
                    "dtlLoc": position,
                }
                for position in positions
            ],
        }],
        "fetched_at": "2026-12-21T12:28:53+0900",
        "station_code_file": "역코드.xlsx",
    }, {"신사", "신논현", "학동"})
    saved, = summary["stations"]
    assert [entry["directions"] for entry in saved["platform_elevators"]] == [
        ["신사", "신논현"], ["신사", "신논현"], [],
    ]


@pytest.mark.parametrize("provider", ["tmap", "kakao"])
def test_nonhyeon_to_sinsa_uses_kric_slash_direction(provider):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("신분당선", "논현", "신사", provider=provider),
    ]))
    assert result["elevator_status"][0]["status"] == "available"


@pytest.mark.parametrize(("from_line", "from_stop", "station", "to_line", "to_stop", "roles"), [
    ("경의중앙선", "가좌", "신촌", "2호선", "이대", ["alight", "board"]),
    ("경의중앙선", "서강대", "공덕", "5호선", "애오개", ["transfer", "transfer"]),
    ("경의중앙선", "응봉", "왕십리", "2호선", "한양대", ["transfer", "transfer"]),
    ("코레일 1호선", "구로", "신도림", "2호선", "문래", ["transfer", "transfer"]),
])
def test_subway_transfer_checks_station_identity(from_line, from_stop, station, to_line, to_stop, roles):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg(from_line, from_stop, station),
        {"mode": "walk"},
        _subway_leg(to_line, station, to_stop),
    ], transfers=1))
    connection = result["elevator_status"][1:3]
    assert [entry["role"] for entry in connection] == roles
    if station == "신촌":
        assert "1번 출입구" in connection[0]["exits"]
        assert connection[1]["status"] == "available"


def test_sinchon_does_not_borrow_ground_elevator_from_the_other_station() -> None:
    catalog = ma.MetroElevatorCatalog({"stations": [{
        "station": "신촌", "line": "2호선", "station_code": "0240",
        "elevators": [{"exit": "1번 출입구", "available": True}],
    }]}, kric_summary={"stations": [{
        "station": "신촌", "line": "경의중앙", "station_code": "P314",
        "platform_elevators": [{"directions": ["가좌"], "available": True}],
    }]})
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("경의중앙선", "신촌", "가좌"),
    ]), catalog=catalog)
    assert result["elevator_status"][0]["status"] == "unknown"
    assert result["elevator_status"][0]["exits"] == []


def test_kric_missing_ground_elevator_is_unknown() -> None:
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("9호선", "여의도", "샛강"),
    ]))
    assert result["elevator_status"][0]["status"] == "unknown"
    assert result["accessible_status"] in ("partially_verified", "unverified")
    reason = "여의도역(9호선)은 KRIC에 지상 엘리베이터 기록이 없어 확인하지 못했어요."
    assert reason in result["accessibility_reason"]
    assert {"type": "subway_station", "reason": reason} in result["unverified_segments"]


@pytest.mark.parametrize(("line", "station", "neighbor", "ground_line", "exit_name", "status"), [
    ("수인분당선", "선릉", "한티", "2호선", "10번 출입구", "available"),
    ("수인분당선", "모란", "태평", "8호선", "11번 출입구", "available"),
    ("9호선", "김포공항", "공항시장", "공항철도", "4번 출입구", "unknown"),
])
def test_kric_uses_shared_station_ground_elevator(line, station, neighbor, ground_line, exit_name, status):
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg(line, station, neighbor),
    ]))
    board = result["elevator_status"][0]
    assert board["line"] == line
    assert board["status"] == status
    assert exit_name in board["exits"]
    ground_note = f"{station}역 지상 연결은 {ground_line} 엘리베이터 기록을 사용했어요."
    assert (ground_note in result["accessibility_reason"]) == (status == "available")


def test_kric_checks_its_own_platform_when_using_shared_ground_elevator() -> None:
    result = ma.evaluate_candidate_accessibility(_subway_candidate(1, [
        _subway_leg("수인분당선", "모란", "수진"),
    ]))
    assert result["elevator_status"][0]["status"] == "unknown"
    assert "모란역에서 이용할 승강장 방향의 엘리베이터 기록을 확인하지 못했어요." in result["accessibility_reason"]


def test_unknown_walk_distance_takes_the_maximum_walk_penalty() -> None:
    legs = [{"mode": "bus", "line": "100"}]
    unknown, zero, long = ma.attach_accessibility([
        _subway_candidate(1, legs, walk_m=None),
        _subway_candidate(2, legs, walk_m=0),
        _subway_candidate(3, legs, walk_m=2000),
    ])
    assert zero["accessibility_score"] - unknown["accessibility_score"] == 25
    assert unknown["accessibility_score"] == long["accessibility_score"]


# ---------------------------------------------------------------------------
# 4. 정렬 규칙: accessible일 때만 blocked 맨 뒤 + 점수 내림차순, 다른 preference 불변
# ---------------------------------------------------------------------------

def test_reason_marks_estimated_walk_only_when_requested() -> None:
    """카카오처럼 첫·끝 도보를 추정한 공급원이면 이유 문장의 도보 거리에 '약'을 붙인다."""
    legs = [
        {"mode": "subway", "line": "수도권1호선", "stops": [{"name": "시청"}, {"name": "서울역"}]},
    ]
    exact = ma.evaluate_candidate_accessibility(_subway_candidate(1, legs, walk_m=420))
    estimated = ma.evaluate_candidate_accessibility(_subway_candidate(1, legs, walk_m=420), walk_estimated=True)
    bus_only = ma.evaluate_candidate_accessibility(
        _subway_candidate(2, [{"mode": "bus", "line": "421"}], walk_m=340), walk_estimated=True,
    )

    assert "도보 420m" in str(exact["accessibility_reason"])
    assert "약" not in str(exact["accessibility_reason"])
    assert "도보 약 420m" in str(estimated["accessibility_reason"])
    assert "도보 약 340m" in str(bus_only["accessibility_reason"])
    assert [c["accessibility_reason"] for c in ma.attach_accessibility(
        [_subway_candidate(1, legs, walk_m=420)], walk_estimated=True,
    )] == [estimated["accessibility_reason"]]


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
        [_subway_leg("수도권4호선", "서울역", "회현", "명동", "충무로")],
        duration_min=28, walk_m=300, transfers=0,
    )
    # c3: 부산2호선 확인 불가(unverified)
    c3 = _subway_candidate(
        3,
        [_subway_leg("부산2호선", "광안", "수영")],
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
    # 같은 상태·같은 점수(지하철 없음, transfers=1, walk_m=300) → duration_min 오름차순
    a = _subway_candidate(1, [{"mode": "bus", "line": "100"}], duration_min=35, walk_m=300, transfers=1)
    b = _subway_candidate(2, [{"mode": "bus", "line": "100"}], duration_min=25, walk_m=300, transfers=1)
    ranked = real_routes._rank_candidates([a, b], "accessible")
    assert [c["candidate_id"] for c in ranked] == ["c2", "c1"]

    # 동점 세부 비교: transfers → walk_m → duration_min 오름차순
    t_more = {
        "candidate_id": "t_more", "accessible_status": "verified", "accessibility_score": 70,
        "transfers": 2, "walk_m": 100, "duration_min": 15,
    }
    t_less_walk_more = {
        "candidate_id": "t_less_walk_more", "accessible_status": "verified", "accessibility_score": 70,
        "transfers": 1, "walk_m": 400, "duration_min": 15,
    }
    t_less_walk_less_slow = {
        "candidate_id": "t_less_walk_less_slow", "accessible_status": "verified", "accessibility_score": 70,
        "transfers": 1, "walk_m": 200, "duration_min": 30,
    }
    t_less_walk_less_fast = {
        "candidate_id": "t_less_walk_less_fast", "accessible_status": "verified", "accessibility_score": 70,
        "transfers": 1, "walk_m": 200, "duration_min": 20,
    }
    tie_ranked = ma.rank_accessible_candidates([
        t_more, t_less_walk_more, t_less_walk_less_slow, t_less_walk_less_fast,
    ])
    assert [c["candidate_id"] for c in tie_ranked] == [
        "t_less_walk_less_fast",
        "t_less_walk_less_slow",
        "t_less_walk_more",
        "t_more",
    ]


def test_accessible_ranking_prioritizes_status_over_score_and_puts_blocked_last() -> None:
    # verified + 환승 2번 + 도보 600m → 85 - 20 - 10 = 55점
    verified_low_score = _subway_candidate(
        1,
        [
            {"mode": "subway", "line": "수도권1호선", "stops": [{"name": "시청"}, {"name": "서울역"}]},
            _subway_leg("수도권4호선", "서울역", "회현", "명동", "충무로"),
            {"mode": "subway", "line": "수도권3호선", "stops": [{"name": "충무로"}, {"name": "을지로3가"}]},
        ],
        duration_min=35, walk_m=600, transfers=2,
    )
    # partially_verified(높은 점수): 지하철 없음, 환승 0, 도보 0 → 70점 (verified 55점보다 높음)
    partial_high_score = _subway_candidate(
        2,
        [{"mode": "bus", "line": "100"}],
        duration_min=20, walk_m=0, transfers=0,
    )
    # partially_verified(낮은 점수): 2호선+수인분당선, 환승 2, 도보 600m → 70 - 20 - 10 = 40점 (unverified 58점보다 낮음)
    partial_low_score = _subway_candidate(
        3,
        [
            {"mode": "subway", "line": "수도권2호선", "stops": [{"name": "삼성"}, {"name": "선릉"}]},
            {"mode": "subway", "line": "수인분당선", "stops": [{"name": "선릉"}, {"name": "선정릉"}]},
        ],
        duration_min=30, walk_m=600, transfers=2,
    )
    # unverified(높은 점수): 부산2호선 직통, 환승 0, 도보 0 → 58점 (verified 55점보다 높음)
    unverified_high_score = _subway_candidate(
        4,
        [_subway_leg("부산2호선", "광안", "수영")],
        duration_min=18, walk_m=0, transfers=0,
    )

    evaluated = ma.attach_accessibility([
        unverified_high_score,
        partial_low_score,
        partial_high_score,
        verified_low_score,
    ])
    by_id = {c["candidate_id"]: c for c in evaluated}
    assert by_id["c1"]["accessible_status"] == "verified"
    assert by_id["c1"]["accessibility_score"] == 55
    assert by_id["c2"]["accessible_status"] == "partially_verified"
    assert by_id["c2"]["accessibility_score"] == 70
    assert by_id["c3"]["accessible_status"] == "partially_verified"
    assert by_id["c3"]["accessibility_score"] == 40
    assert by_id["c4"]["accessible_status"] == "unverified"
    assert by_id["c4"]["accessibility_score"] == 58
    assert by_id["c1"]["accessibility_score"] < by_id["c4"]["accessibility_score"]

    # blocked는 점수가 인위적으로 높아도 항상 맨 뒤
    blocked_high_score = {
        "candidate_id": "c5",
        "accessible_status": "blocked",
        "accessibility_score": 99,
        "transfers": 0,
        "walk_m": 0,
        "duration_min": 5,
    }

    ranked = ma.rank_accessible_candidates([
        blocked_high_score,
        by_id["c4"],
        by_id["c3"],
        by_id["c2"],
        by_id["c1"],
    ])
    # verified(55) → partially_verified(70 → 40) → unverified(58) → blocked(99)
    assert [c["candidate_id"] for c in ranked] == ["c1", "c2", "c3", "c4", "c5"]
    assert [c["accessible_status"] for c in ranked] == [
        "verified", "partially_verified", "partially_verified", "unverified", "blocked",
    ]


# ---------------------------------------------------------------------------
# 5. 모의 응답 & 실제 응답(notices 출처 + 저장된 예전 결과 호환)
# ---------------------------------------------------------------------------

def test_mock_route_includes_partial_and_blocked_candidates_and_notices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    with TestClient(app) as client:
        response = client.post(
            _RETURN,
            headers={"X-Mock-Scenario": "sync_ready"},
            json={**_BASE_BODY, "request_id": "mock-acc-0001", "route_preference": "accessible"},
        )
        assert response.status_code == 200
        lookup = client.get(
            f"{_RETURN}/{response.json()['route_request_id']}",
            headers={_TOKEN: response.headers[_TOKEN]},
        )
    body = response.json()
    candidates = body["route_candidates"]
    assert len(candidates) == 2
    assert all(_ACCESSIBILITY_KEYS <= set(c) for c in candidates)
    assert candidates[0]["accessible_status"] == "partially_verified"
    assert "승강장 방향" in candidates[0]["accessibility_reason"]
    assert candidates[1]["accessible_status"] == "blocked"
    assert "7번 출입구" in candidates[0]["elevator_status"][-1]["exits"]
    assert "망원역" in candidates[1]["accessibility_reason"]
    assert ma.ACCESSIBILITY_SOURCE_NOTICE in body["notices"]
    assert ma.BLOCKED_CANDIDATE_NOTICE in body["notices"]
    assert lookup.status_code == 200
    for candidate in candidates + lookup.json()["route_candidates"]:
        assert _ACCESSIBILITY_KEYS <= set(candidate)
        assert all(set(entry) == _ELEVATOR_STATUS_KEYS for entry in candidate["elevator_status"])
        assert all(set(segment) == {"type", "reason"} for segment in candidate["unverified_segments"])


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
            "legs": [_subway_leg("수도권4호선", "서울역", "회현", "명동", "충무로")],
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
# 6. 실시간 API 백그라운드 갱신(MockTransport), 1시간 캐시, 실패 10분 대기, 중복 방지, 키 마스킹
# ---------------------------------------------------------------------------


def _live_response(use_yn: str) -> httpx2.Response:
    rows = [{
        "STN_CD": "0423",
        "STN_NM": "충무로(4)",
        "ELVTR_NM": "충무로 7번 외부#1",
        "OPR_SEC": "B1-1F",
        "INSTL_PSTN": "7번 출입구",
        "USE_YN": use_yn,
        "ELVTR_SE": "EV",
    }, {
        "STN_CD": "0423",
        "STN_NM": "충무로(4)",
        "ELVTR_NM": "충무로 내부",
        "OPR_SEC": "B3-B1",
        "INSTL_PSTN": "명동 방면3-3",
        "USE_YN": use_yn,
        "ELVTR_SE": "EV",
    }]
    return httpx2.Response(200, json={
        "SeoulMetroFaciInfo": {
            "list_total_count": 2,
            "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상"},
            "row": rows,
        },
    })


def test_live_refresh_is_nonblocking_caches_one_hour_and_deduplicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "SUPER_SECRET_SEOUL_KEY_999"
    calls: list[str] = []
    use_yn_state = ["보수중"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if "/1/1000/" in request.url.path:
            return _live_response(use_yn_state[0])
        return httpx2.Response(500)

    monkeypatch.setenv("METRO_ELEVATOR_LIVE", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", secret_key)

    now = [1000.0]
    pending: list[Callable[[], None]] = []
    manager = ma._CatalogManager(clock=lambda: now[0], runner=pending.append)
    transport = httpx2.MockTransport(handler)

    # ① 첫 호출: 저장 파일을 즉시 반환하고 백그라운드 갱신 1건만 예약
    cat1 = manager.get(transport=transport)
    assert cat1.match("충무로", "4호선").status == "available"
    assert len(calls) == 0
    assert len(pending) == 1

    # ⑤ 갱신 중 중복 호출: 추가 갱신을 시작하지 않음
    cat1_dup = manager.get(transport=transport)
    assert cat1_dup is cat1
    assert len(pending) == 1
    assert len(calls) == 0

    # ② 백그라운드 갱신 완료 뒤 호출: 실시간 값 반환
    pending.pop(0)()
    assert len(calls) == 1
    cat2 = manager.get(transport=transport)
    assert cat2.match("충무로", "4호선").status == "maintenance"
    platform, = cat2.match("충무로", "4호선").platform_elevators
    assert platform.directions == ("명동",)
    assert platform.available is False
    assert cat2.match_kric("강남", "신분당선").installation_only
    assert len(pending) == 0
    assert len(calls) == 1

    # ③ 1시간 미만(3599초 경과): 재호출 없이 실시간 캐시 유지
    now[0] += ma.CACHE_TTL_SECONDS - 1
    cat3 = manager.get(transport=transport)
    assert cat3 is cat2
    assert len(pending) == 0
    assert len(calls) == 1

    # ③ 1시간 경과(3600초): 이전 실시간 값을 즉시 돌려주고 뒤에서 새 갱신 시작
    now[0] += 1
    use_yn_state[0] = "사용가능"
    cat4 = manager.get(transport=transport)
    assert cat4 is cat2
    assert cat4.match("충무로", "4호선").status == "maintenance"
    assert len(pending) == 1
    assert len(calls) == 1

    # 새 갱신 완료 뒤에는 갱신된 실시간 값 반환
    pending.pop(0)()
    assert len(calls) == 2
    cat5 = manager.get(transport=transport)
    assert cat5 is not cat2
    assert cat5.match("충무로", "4호선").status == "available"
    assert cat5.match("충무로", "4호선").platform_elevators[0].available
    assert len(pending) == 0


def test_live_refresh_backs_off_ten_minutes_after_failure_and_redacts_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "SUPER_SECRET_SEOUL_KEY_999"
    calls: list[str] = []
    should_fail = [True]

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        if should_fail[0]:
            raise httpx2.ConnectError(f"failed url with {secret_key}")
        return _live_response("보수중")

    monkeypatch.setenv("METRO_ELEVATOR_LIVE", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", secret_key)

    now = [2000.0]
    pending: list[Callable[[], None]] = []
    manager = ma._CatalogManager(clock=lambda: now[0], runner=pending.append)
    transport = httpx2.MockTransport(handler)

    # 첫 호출 → 저장 파일 즉시 반환 + 백그라운드 작업 1건
    static_cat = manager.get(transport=transport)
    assert static_cat.match("충무로", "4호선").status == "available"
    assert len(pending) == 1

    # 실패 실행 → ⑥ 키 마스킹 확인 + 실패 시각 기록
    with caplog.at_level(logging.WARNING):
        pending.pop(0)()
    assert len(calls) == 1
    assert secret_key not in caplog.text

    # ④ 실패 뒤 10분 안(0초, 300초, 599초): 갱신 시작 안 함(HTTP 호출 증가 없음), 저장 파일 유지
    for elapsed in (0.0, 300.0, 299.0):
        now[0] += elapsed
        fallback_cat = manager.get(transport=transport)
        assert fallback_cat is static_cat
        assert len(pending) == 0
        assert len(calls) == 1

    # ④ 10분(600초) 경과: 다시 갱신 시작 → 성공 후 실시간 값 반영
    now[0] += 1.0
    should_fail[0] = False
    still_static = manager.get(transport=transport)
    assert still_static is static_cat
    assert len(pending) == 1
    pending.pop(0)()
    assert len(calls) == 2

    live_cat = manager.get(transport=transport)
    assert live_cat.match("충무로", "4호선").status == "maintenance"

    # 기존 실시간 값이 있는 상태에서 1시간 뒤 갱신이 실패해도 이전 실시간 값 유지 + 10분 대기
    now[0] += ma.CACHE_TTL_SECONDS
    should_fail[0] = True
    stale_live = manager.get(transport=transport)
    assert stale_live is live_cat
    assert len(pending) == 1
    with caplog.at_level(logging.WARNING):
        pending.pop(0)()
    assert len(calls) == 3
    assert secret_key not in caplog.text

    now[0] += ma.RETRY_AFTER_FAILURE_SECONDS - 1
    kept_live = manager.get(transport=transport)
    assert kept_live is live_cat
    assert len(pending) == 0
    assert len(calls) == 3

    now[0] += 1
    kept_live_retry = manager.get(transport=transport)
    assert kept_live_retry is live_cat
    assert len(pending) == 1


def test_live_refresh_default_daemon_thread_does_not_block_get(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "SUPER_SECRET_SEOUL_KEY_999"
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    worker_is_daemon: list[bool] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        worker_is_daemon.append(threading.current_thread().daemon)
        started.set()
        assert release.wait(timeout=3.0)
        return _live_response("보수중")

    monkeypatch.setenv("METRO_ELEVATOR_LIVE", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", secret_key)

    original_refresh = ma._CatalogManager._refresh_in_background

    class _TrackedManager(ma._CatalogManager):
        def _refresh_in_background(self, **kwargs: Any) -> None:
            try:
                original_refresh(self, **kwargs)
            finally:
                finished.set()

    manager = _TrackedManager()
    transport = httpx2.MockTransport(handler)
    try:
        # HTTP 핸들러가 막혀 있어도 get()은 저장 파일로 즉시 반환한다
        first = manager.get(transport=transport)
        assert first.match("충무로", "4호선").status == "available"
        assert started.wait(timeout=3.0)
        assert worker_is_daemon == [True]
    finally:
        release.set()

    assert finished.wait(timeout=3.0)
    second = manager.get(transport=transport)
    assert second.match("충무로", "4호선").status == "maintenance"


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
                [_subway_leg("수도권4호선", "서울역", "회현", "명동", "충무로")],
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
