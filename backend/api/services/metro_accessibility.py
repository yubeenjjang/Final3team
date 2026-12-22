"""서울교통공사와 KRIC 승강기 정보 기반 이동 편의 판정·점수·정렬 서비스.

데이터 출처:
- 기본: 저장된 ``backend/api/data/seoul_metro_elevators.json``
- 다른 운영사: 저장된 ``backend/api/data/kric_station_elevators.json`` (설치 정보)
- 선택: ``METRO_ELEVATOR_LIVE=true``와 ``SEOUL_OPEN_API_KEY``가 함께 설정된 경우
  서울 열린데이터 ``SeoulMetroFaciInfo`` API를 1,000건씩 호출해 1시간 동안 캐시한다.
  실시간 갱신은 경로 응답을 막지 않도록 백그라운드 데몬 스레드에서 비동기로 수행하며,
  갱신 전·만료 중에는 이전 실시간 값(없으면 저장 파일)을 즉시 반환한다.
  갱신이 실패하면 10분(``RETRY_AFTER_FAILURE_SECONDS``) 동안 재시도하지 않고
  기존 실시간 값 또는 저장 파일을 유지한다.

정렬 규칙(``route_preference='accessible'``):
1. ``blocked`` 후보는 제외하지 않고 항상 맨 뒤로 보낸다.
2. 상태 우선순위: ``verified`` → ``partially_verified`` → ``unverified`` → ``blocked``.
3. 같은 상태 안에서는 ``accessibility_score`` 내림차순.
4. 동점이면 ``transfers`` → ``walk_m`` → ``duration_min`` 오름차순.

지하철 구간이 없는 후보(버스·도보만 등)의 상태 규칙:
- 지하철 승강기 판정 대상 역이 없으므로 ``unverified``로 내리지 않고
  ``partially_verified``로 분류한다(도보 구간의 계단·경사는 미확인).
- 점수는 환승 횟수·도보 거리·도보 구간 수만으로 계산한다.

문구 원칙:
- "휠체어 가능" 같은 단정 표현을 쓰지 않고, "이동 편의 정보가 확인된 경로" 등
  관측된 정보 범위만 안내한다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from math import inf
from pathlib import Path
from typing import Any, Literal

import httpx2

from api.data.build_kric_station_elevators import SOURCE_NAME as KRIC_SOURCE_NAME
from api.providers.seoul_metro_elevators import fetch_live_elevator_summary
from api.services.metro_station_access import load_stations
from api.services.seoul_areas import point_distance_m

logger = logging.getLogger(__name__)

# 출처·안내 문구 상수
ACCESSIBILITY_SOURCE_NAME = "서울교통공사 승강기 가동현황(공공누리)"
ACCESSIBILITY_SOURCE_NOTICE = f"지하철 승강기 정보 출처: {ACCESSIBILITY_SOURCE_NAME}, {KRIC_SOURCE_NAME}"
BLOCKED_CANDIDATE_NOTICE = "지상 엘리베이터가 없거나 필요한 엘리베이터가 점검 중인 경로는 뒤로 정렬했어요."
_KRIC_INSTALLATION_NOTICE = "설치 정보 기준(가동 여부 미확인)"

# 실시간 새로고침 설정
_LIVE_REFRESH_ENV = "METRO_ELEVATOR_LIVE"
_SEOUL_KEY_ENV = "SEOUL_OPEN_API_KEY"
CACHE_TTL_SECONDS = 3600
RETRY_AFTER_FAILURE_SECONDS = 600

DEFAULT_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "seoul_metro_elevators.json"
_KRIC_DATA_PATH = DEFAULT_DATA_PATH.with_name("kric_station_elevators.json")

AccessibleStatus = Literal["verified", "partially_verified", "unverified", "blocked"]
StationRole = Literal["board", "transfer", "alight"]
StationElevatorStatus = Literal["available", "maintenance", "none", "unknown"]

# ---------------------------------------------------------------------------
# 점수 계산 상수 (0~100 정수, 높을수록 이동 편함)
# ---------------------------------------------------------------------------
# 최종 점수 = clamp(0, 100,
#   상태 기본 점수
#   + 직통 확인 보너스(verified && transfers == 0)
#   - min(MAX_TRANSFER_PENALTY, transfers * TRANSFER_PENALTY)
#   - 도보 60m당 1점(최대 25점), 거리를 모를 때는 최대 감점
#   - min(MAX_WALK_LEG_PENALTY, max(0, walk_leg_count - WALK_LEG_FREE_COUNT) * EXTRA_WALK_LEG_PENALTY)
# )
# blocked 상태는 상한 BLOCKED_MAX_SCORE로 제한하고, 정렬 시 항상 맨 뒤로 보낸다.
STATUS_BASE_SCORE: dict[AccessibleStatus, int] = {
    "verified": 85,
    "partially_verified": 70,
    "unverified": 58,
    "blocked": 25,
}
VERIFIED_DIRECT_BONUS = 10
TRANSFER_PENALTY = 10
MAX_TRANSFER_PENALTY = 30
WALK_METERS_PER_POINT = 60
MAX_WALK_PENALTY = 25
WALK_LEG_FREE_COUNT = 2
EXTRA_WALK_LEG_PENALTY = 3
MAX_WALK_LEG_PENALTY = 9
BLOCKED_MAX_SCORE = 35

_WALK_UNVERIFIED_ITEM: dict[str, str] = {
    "type": "walk_slope_stairs",
    "reason": "도보 구간의 계단·경사 정보는 확인되지 않았어요.",
}
_NO_SUBWAY_UNVERIFIED_ITEM: dict[str, str] = {
    "type": "no_subway_segment",
    "reason": "지하철 구간이 없어 승강기 정보를 적용하지 않았어요.",
}

# 서울교통공사 1~8호선 정규화 규칙
_SEOUL_METRO_LINES = frozenset(f"{n}호선" for n in range(1, 9))
_NON_SEOUL_LINE_PREFIXES = (
    "인천", "부산", "대구", "대전", "광주", "용인", "의정부", "김포",
    "신분당", "수인", "분당", "경의", "경춘", "경강", "공항", "우이", "신림",
    "서해", "동해", "gtx", "ktx", "srt", "itx", "9호선",
)
_LINE_NUMBER_RE = re.compile(r"([1-8])\s*호선")
_PARENS_RE = re.compile(r"\([^)]*\)")
_EXIT_NUMBER_RE = re.compile(r"\d+(?:-\d+)?번\s*(?:출입구|출구)")
_PLATFORM_BERTH_RE = re.compile(r"\d+\s*-\s*\d+")
_ISLAND_PLATFORM_RE = re.compile(r"(?:섬식승강장|승강장(?:상하선)?\(섬식\))$")
_MAX_TRANSFER_DISTANCE_M = 500

_KRIC_LINE_ALIASES = {
    "공항철도": "공항",
    "신분당선": "신분당",
    "수인분당선": "수인분당",
    "분당선": "수인분당",
    "경의중앙선": "경의중앙",
    "경춘선": "경춘",
    "경강선": "경강",
    "우이신설선": "우이신설",
    "우이신설경전철": "우이신설",
    "의정부경전철": "의정부",
    "의정부경전철의정부": "의정부",
    "용인에버라인": "에버라인",
    "용인경전철": "에버라인",
    "김포도시철도": "김포골드라인",
    "김포골드": "김포골드라인",
    "gtxa": "GTX-A",
}
_KRIC_LINE_PREFIX_RE = re.compile(r"^(?:수도권|서울|지하철|도시철도|코레일|한국철도공사)+")
_KRIC_OPERATOR_RE = re.compile(r"코레일|한국철도공사")

# 같은 역·호선의 KRIC 자료도 없을 때 공용 출입구를 미확인으로 표시한다.
_SHARED_STATION_LINES: dict[str, tuple[str, ...]] = {
    "가산디지털단지": ("코레일 1호선",),
    "강남": ("신분당선",),
    "강남구청": ("수인분당선",),
    "고속터미널": ("9호선",),
    "공덕": ("공항철도", "경의중앙선"),
    "김포공항": ("9호선", "공항철도", "김포골드라인", "서해선"),
    "당산": ("9호선",),
    "노량진": ("9호선",),
    "도곡": ("수인분당선",),
    "도봉산": ("코레일 1호선",),
    "동작": ("9호선",),
    "디지털미디어시티": ("공항철도", "경의중앙선"),
    "모란": ("수인분당선",),
    "별내": ("경춘선",),
    "보라매": ("신림선",),
    "보문": ("우이신설선",),
    "복정": ("수인분당선",),
    "부평구청": ("인천1호선",),
    "상봉": ("경의중앙선", "경춘선"),
    "서울역": ("공항철도", "경의중앙선", "GTX-A"),
    "석계": ("코레일 1호선",),
    "석촌": ("9호선",),
    "선릉": ("수인분당선",),
    "성신여대입구": ("우이신설선",),
    "수서": ("수인분당선", "GTX-A"),
    "신길": ("코레일 1호선",),
    "신내": ("경춘선",),
    "신도림": ("코레일 1호선",),
    "신림": ("신림선",),
    "신설동": ("우이신설선",),
    "양재": ("신분당선",),
    "여의도": ("9호선",),
    "연신내": ("GTX-A",),
    "온수": ("코레일 1호선",),
    "올림픽공원": ("9호선",),
    "옥수": ("경의중앙선",),
    "왕십리": ("경의중앙선", "수인분당선"),
    "이촌": ("경의중앙선",),
    "종합운동장": ("9호선",),
    "창동": ("코레일 1호선",),
    "청량리": ("경의중앙선", "경춘선", "수인분당선"),
    "홍대입구": ("공항철도", "경의중앙선"),
    "효창공원앞": ("경의중앙선",),
}

# 역명 변경·통합역 별칭
_STATION_NAME_ALIASES: dict[str, str] = {
    "당고개": "불암산",
    "뚝섬유원지": "자양",
}
# 동일 복합역이나 원본 데이터에 다른 호선 코드로만 등록된 서울교통공사 환승역
_COMPLEX_LINE_FALLBACKS: dict[tuple[str, str], tuple[str, str]] = {
    ("충무로", "3호선"): ("충무로", "4호선"),
    ("이수", "4호선"): ("총신대입구", "4호선"),
    ("총신대입구", "7호선"): ("이수", "7호선"),
}
# 충무로의 3·4호선 내부 엘리베이터는 모두 4호선 역 코드로 들어온다.
_CHUNGMURO_LINE_3_DIRECTIONS = frozenset({"을지로3가", "동대입구"})


@dataclass(frozen=True)
class ElevatorEntry:
    exit: str
    section: str
    use_yn: str
    available: bool


@dataclass(frozen=True)
class PlatformElevator:
    directions: tuple[str, ...]
    available: bool
    island_platform: bool


@dataclass(frozen=True)
class StationRecord:
    station_code: str
    station: str
    raw_name: str
    line: str
    elevators: tuple[ElevatorEntry, ...]
    platform_elevators: tuple[PlatformElevator, ...]


@dataclass(frozen=True)
class StationMatch:
    station_code: str
    station: str
    line: str
    raw_name: str
    elevators: tuple[ElevatorEntry, ...]
    status: StationElevatorStatus
    exits: tuple[str, ...]
    maintenance_exits: tuple[str, ...]
    platform_elevators: tuple[PlatformElevator, ...]
    installation_only: bool
    shared_ground_line: str | None = None


@dataclass(frozen=True)
class StationTarget:
    name: str
    line: str | None
    role: StationRole
    neighbor: str | None
    boarding: bool


def normalize_seoul_metro_line(line: str | None) -> str | None:
    """TMAP·사용자 노선 문자열을 서울교통공사 ``'1호선'``~``'8호선'``으로 정규화한다.

    수인분당선·신분당선·경의중앙선·9호선·인천1호선 등 서울교통공사 1~8호선 외 노선은
    ``None``을 반환한다.
    """
    if not line or not isinstance(line, str):
        return None
    compact = re.sub(r"\s+", "", line).strip()
    if not compact:
        return None
    lowered = compact.casefold()
    for prefix in _NON_SEOUL_LINE_PREFIXES:
        if prefix in lowered:
            return None
    # "수도권4호선", "수도권 2호선", "서울4호선", "4호선", "2호선(외선)" 등 허용
    match = _LINE_NUMBER_RE.search(compact)
    if not match:
        return None
    # 앞에 허용된 지역·접두어("수도권", "서울", "지하철") 외의 지역명이 붙어 있으면 제외
    prefix_text = compact[:match.start()]
    cleaned_prefix = re.sub(r"^(수도권|서울|지하철|도시철도)+", "", prefix_text)
    if cleaned_prefix:
        return None
    normalized = f"{match.group(1)}호선"
    return normalized if normalized in _SEOUL_METRO_LINES else None


def normalize_station_name(name: str | None) -> str:
    """역 이름에서 공백·괄호 부역명/호선 표기(예: '서울역(1)', '자양(뚝섬한강공원)')를 정리한다."""
    if not name or not isinstance(name, str):
        return ""
    stripped = _PARENS_RE.sub("", name).strip()
    return re.sub(r"\s+", "", stripped)


def _kric_line(line: str) -> str:
    compact = normalize_station_name(line).casefold().replace("·", "").replace("-", "")
    compact = _KRIC_LINE_PREFIX_RE.sub("", compact).removesuffix("급행")
    return _KRIC_LINE_ALIASES.get(compact, compact)


def _direction_key(name: str) -> str:
    normalized = normalize_station_name(name)
    if normalized != "서울역":
        normalized = normalized.removesuffix("역")
    if normalized == "총신대입구":
        return "이수"
    return _STATION_NAME_ALIASES.get(normalized, normalized)


@lru_cache(maxsize=1)
def _station_positions() -> dict[tuple[str, str], list[dict[str, Any]]]:
    # T-DATA는 운행 노선과 일부 구간의 시설 노선을 함께 표기한다.
    aliases = {
        "경부선": "1호선", "경인선": "1호선", "장항선": "1호선",
        "일산선": "3호선", "과천선": "4호선", "안산선": "4호선", "진접선": "4호선",
        "공항철도1호선": "공항", "별내선": "8호선", "수인선": "수인분당",
        "에버라인선": "에버라인", "의정부선": "의정부",
    }
    positions = defaultdict(list)
    for row in load_stations():
        line = aliases.get(row["line"], _kric_line(row["line"]))
        positions[(_direction_key(row["name"]), line)].append(row)
    return positions


def _same_station_complex(first_name: str, first_line: str, second_name: str, second_line: str) -> bool:
    name = _direction_key(first_name)
    if name != _direction_key(second_name):
        return False
    first_key, second_key = _kric_line(first_line), _kric_line(second_line)
    positions = _station_positions()
    first_rows = positions.get((name, first_key), ())
    second_rows = positions.get((name, second_key), ())
    if any(
        a["station_id"] == b["station_id"]
        or point_distance_m(a["lat"], a["lng"], b["lat"], b["lng"]) <= _MAX_TRANSFER_DISTANCE_M
        for a in first_rows
        for b in second_rows
    ):
        return True
    # 공용역 목록은 T-DATA에 빠진 노선이나 끝점이 멀리 떨어진 연결의 근거로 쓴다.
    connected_lines = {_kric_line(line) for line in _SHARED_STATION_LINES.get(name, ())}
    return (
        (first_key in connected_lines and (second_key in connected_lines or bool(second_rows)))
        or (second_key in connected_lines and bool(first_rows))
    )


def _platform_directions(entry: dict[str, Any], line: str, *, kric: bool) -> tuple[str, ...]:
    directions = tuple(dict.fromkeys(_direction_key(name) for name in entry.get("directions", [])))
    position = entry.get("position") or ""
    if kric or not position:
        return directions
    if "환승통로" in position or "대합실" in position:
        if not _PLATFORM_BERTH_RE.search(position):
            return ()
        # 이촌처럼 통로가 다른 노선 승강장에 닿으면 그 노선 방면은 별도다.
        return tuple(name for name in directions if (name, line) in _station_positions())
    return directions


def _station_record(item: dict[str, Any], station: str, line: str, *, kric: bool = False) -> StationRecord:
    return StationRecord(
        station_code=str(item.get("station_code") or "").strip(),
        station=station,
        raw_name=str(item.get("raw_name") or item.get("station") or station).strip(),
        line=line,
        elevators=tuple(
            ElevatorEntry(
                exit=str(ev.get("exit") or "").strip(),
                section=str(ev.get("section") or "").strip(),
                use_yn=str(ev.get("use_yn") or "").strip(),
                available=bool(ev.get("available")),
            )
            for ev in item.get("elevators", [])
            if isinstance(ev, dict)
        ),
        platform_elevators=tuple(
            PlatformElevator(
                directions=_platform_directions(ev, line, kric=kric),
                available=bool(ev.get("available")),
                island_platform=bool(_ISLAND_PLATFORM_RE.search("".join((ev.get("position") or "").split()))),
            )
            for ev in item.get("platform_elevators", [])
            if isinstance(ev, dict)
        ),
    )


class MetroElevatorCatalog:
    """서울교통공사 가동 정보와 KRIC 설치 정보를 역·호선별로 조회한다."""

    def __init__(self, summary: dict[str, Any], *, kric_summary: dict[str, Any] | None = None) -> None:
        self.source = str(summary.get("source") or ACCESSIBILITY_SOURCE_NAME)
        self._by_station_line: dict[tuple[str, str], StationRecord] = {}
        self._by_station: dict[str, list[StationRecord]] = defaultdict(list)
        self._kric_by_station: dict[str, dict[str, StationRecord]] = defaultdict(dict)

        for item in summary.get("stations", []):
            if not isinstance(item, dict):
                continue
            station = normalize_station_name(str(item.get("station") or ""))
            line = str(item.get("line") or "").strip()
            if not station or line not in _SEOUL_METRO_LINES:
                continue
            record = _station_record(item, station, line)
            self._by_station_line[(station, line)] = record
            self._by_station[station].append(record)

        for item in (kric_summary or {}).get("stations", []):
            station = normalize_station_name(item["station"])
            raw_line = item["line"]
            self._kric_by_station[station][_kric_line(raw_line)] = _station_record(item, station, raw_line, kric=True)

    @property
    def station_count(self) -> int:
        return len(self._by_station_line)

    def _candidate_names(self, station_name: str) -> list[str]:
        base = normalize_station_name(station_name)
        if not base:
            return []
        candidates: list[str] = [base]
        # '서울역'처럼 본래 이름에 '역'이 들어가는 경우를 우선 확인한 뒤에만 끝의 '역'을 뗀다.
        if base.endswith("역") and len(base) > 1:
            candidates.append(base[:-1])
        expanded: list[str] = []
        for candidate in candidates:
            if candidate not in expanded:
                expanded.append(candidate)
            alias = _STATION_NAME_ALIASES.get(candidate)
            if alias and alias not in expanded:
                expanded.append(alias)
        return expanded

    def _build_match(
        self,
        record: StationRecord,
        elevators: tuple[ElevatorEntry, ...],
        *,
        line: str | None = None,
        installation_only: bool = False,
        shared_ground_line: str | None = None,
    ) -> StationMatch:
        exits = tuple(dict.fromkeys(ev.exit for ev in elevators if ev.available and ev.exit))
        maintenance_exits = tuple(
            dict.fromkeys(ev.exit for ev in elevators if not ev.available and ev.exit)
        )
        if not elevators:
            status: StationElevatorStatus = "unknown" if installation_only else "none"
        elif any(ev.available for ev in elevators):
            status = "available"
        else:
            status = "maintenance"
        display_line = line or record.line
        platforms = record.platform_elevators
        if not installation_only and record.station == "충무로":
            platforms = tuple(
                ev for ev in platforms
                if bool(_CHUNGMURO_LINE_3_DIRECTIONS.intersection(ev.directions)) == (display_line == "3호선")
            )
        return StationMatch(
            station_code=record.station_code,
            station=record.station,
            line=display_line,
            raw_name=record.raw_name,
            elevators=elevators,
            status=status,
            exits=exits,
            maintenance_exits=maintenance_exits,
            platform_elevators=platforms,
            installation_only=installation_only,
            shared_ground_line=shared_ground_line,
        )

    def _complex_elevators(self, record: StationRecord) -> tuple[ElevatorEntry, ...]:
        """환승역에서 한 노선 코드에만 출입구 엘리베이터가 등록된 경우 같은 역 복합체 자료를 모은다."""
        combined: list[ElevatorEntry] = []
        for sibling in self._by_station.get(record.station, ()):
            if sibling is record or _same_station_complex(record.station, record.line, sibling.station, sibling.line):
                combined.extend(sibling.elevators)
        return tuple(combined)

    def match(self, station_name: str | None, line: str | None = None) -> StationMatch | None:
        """역 이름과 호선으로 서울교통공사 1~8호선 역을 찾는다. 못 찾으면 ``None``."""
        if not station_name:
            return None
        names = self._candidate_names(station_name)
        if not names:
            return None

        if line is not None and str(line).strip():
            norm_line = normalize_seoul_metro_line(line)
            if norm_line is None:
                return None
            for name in names:
                record = self._by_station_line.get((name, norm_line))
                if record is not None:
                    elevators = record.elevators or self._complex_elevators(record)
                    return self._build_match(record, elevators)
                fallback = _COMPLEX_LINE_FALLBACKS.get((name, norm_line))
                if fallback is not None:
                    fb_record = self._by_station_line.get(fallback)
                    if fb_record is not None:
                        elevators = fb_record.elevators or self._complex_elevators(fb_record)
                        return self._build_match(fb_record, elevators, line=norm_line)
            return None

        # 호선이 생략된 경우: 카탈로그에 역 이름이 있으면 대표 레코드 + 복합체 승강기 사용
        for name in names:
            records = self._by_station.get(name)
            if records:
                primary = records[0]
                elevators = self._complex_elevators(primary)
                return self._build_match(primary, elevators)
        return None

    def match_kric(self, station_name: str, line: str | None) -> StationMatch | None:
        if not line:
            return None
        line_key = _kric_line(line)
        for name in self._candidate_names(station_name):
            records = self._kric_by_station.get(name, {})
            record = records.get(line_key)
            if record is None:
                continue
            elevators = record.elevators
            shared_ground_line = None
            if not elevators:
                # 가동 정보가 있는 서울교통공사부터 확인하고, 승강장은 KRIC의 해당 노선 자료를 쓴다.
                shared_ground = next(
                    (
                        sibling
                        for sibling in (*self._by_station.get(name, ()), *records.values())
                        if _kric_line(sibling.line) != line_key
                        and any(ev.available for ev in sibling.elevators)
                        and _same_station_complex(record.station, record.line, sibling.station, sibling.line)
                    ),
                    None,
                )
                if shared_ground is not None:
                    elevators = shared_ground.elevators
                    shared_ground_line = "공항철도" if shared_ground.line == "공항" else shared_ground.line
            return self._build_match(
                record, elevators, line=line, installation_only=True, shared_ground_line=shared_ground_line,
            )
        return None


# ---------------------------------------------------------------------------
# 실시간 API 백그라운드 갱신(선택) + 1시간 캐시 + 실패 10분 대기 + 저장 파일 폴백
# ---------------------------------------------------------------------------


def _start_daemon_thread(target: Callable[[], None]) -> None:
    thread = threading.Thread(target=target, name="metro-elevator-refresh", daemon=True)
    thread.start()


class _CatalogManager:
    def __init__(
        self,
        data_path: Path = DEFAULT_DATA_PATH,
        *,
        clock: Callable[[], float] = time.monotonic,
        runner: Callable[[Callable[[], None]], Any] = _start_daemon_thread,
    ) -> None:
        self._data_path = data_path
        self._clock = clock
        self._runner = runner
        self._lock = threading.Lock()
        self._static_catalog: MetroElevatorCatalog | None = None
        self._live_catalog: MetroElevatorCatalog | None = None
        self._live_fetched_at: float | None = None
        self._last_failed_at: float | None = None
        self._refreshing: bool = False
        self._generation: int = 0

    def _load_static(self) -> MetroElevatorCatalog:
        if self._static_catalog is None:
            summary = json.loads(self._data_path.read_text(encoding="utf-8"))
            self._static_catalog = self._build_catalog(summary)
        return self._static_catalog

    def _build_catalog(self, summary: dict[str, Any]) -> MetroElevatorCatalog:
        kric_summary = json.loads(_KRIC_DATA_PATH.read_text(encoding="utf-8"))
        return MetroElevatorCatalog(summary, kric_summary=kric_summary)

    def _refresh_in_background(
        self,
        *,
        api_key: str,
        transport: httpx2.BaseTransport | None,
        clock: Callable[[], float],
        generation: int,
    ) -> None:
        try:
            summary = fetch_live_elevator_summary(api_key, transport=transport)
            catalog = self._build_catalog(summary)
        except Exception as error:
            failed_at = float(clock())
            logger.warning(
                "승강기 실시간 갱신 실패, 기존 캐시 또는 저장 파일을 사용합니다: %s",
                error,
            )
            with self._lock:
                if self._generation == generation:
                    self._last_failed_at = failed_at
                    self._refreshing = False
            return

        fetched_at = float(clock())
        with self._lock:
            if self._generation == generation:
                self._live_catalog = catalog
                self._live_fetched_at = fetched_at
                self._last_failed_at = None
                self._refreshing = False

    def get(
        self,
        *,
        force_refresh: bool = False,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
        runner: Callable[[Callable[[], None]], Any] | None = None,
    ) -> MetroElevatorCatalog:
        active_clock = clock if clock is not None else self._clock
        active_runner = runner if runner is not None else self._runner
        live_enabled = os.environ.get(_LIVE_REFRESH_ENV, "").strip().lower() == "true"
        api_key = os.environ.get(_SEOUL_KEY_ENV, "").strip()

        should_refresh = False
        generation = 0

        with self._lock:
            if live_enabled and api_key:
                now = float(active_clock())
                needs_refresh = (
                    self._live_catalog is None
                    or self._live_fetched_at is None
                    or (now - self._live_fetched_at) >= CACHE_TTL_SECONDS
                )
                in_failure_backoff = (
                    self._last_failed_at is not None
                    and (now - self._last_failed_at) < RETRY_AFTER_FAILURE_SECONDS
                )
                if not self._refreshing and (force_refresh or (needs_refresh and not in_failure_backoff)):
                    self._refreshing = True
                    generation = self._generation
                    should_refresh = True

                result = self._live_catalog if self._live_catalog is not None else self._load_static()
            else:
                result = self._load_static()

        if should_refresh:
            def _job() -> None:
                self._refresh_in_background(
                    api_key=api_key,
                    transport=transport,
                    clock=active_clock,
                    generation=generation,
                )

            try:
                active_runner(_job)
            except Exception as error:
                failed_at = float(active_clock())
                logger.warning(
                    "승강기 실시간 갱신 시작 실패, 기존 캐시 또는 저장 파일을 사용합니다: %s",
                    error,
                )
                with self._lock:
                    if self._generation == generation:
                        self._last_failed_at = failed_at
                        self._refreshing = False

        return result

    def reset(self) -> None:
        with self._lock:
            self._generation += 1
            self._static_catalog = None
            self._live_catalog = None
            self._live_fetched_at = None
            self._last_failed_at = None
            self._refreshing = False


_catalog_manager = _CatalogManager()


def get_elevator_catalog(
    *,
    force_refresh: bool = False,
    transport: httpx2.BaseTransport | None = None,
) -> MetroElevatorCatalog:
    """기본 저장 JSON(또는 활성화된 1시간 실시간 캐시) 승강기 카탈로그를 즉시 반환한다."""
    return _catalog_manager.get(force_refresh=force_refresh, transport=transport)


def reset_catalog_cache() -> None:
    """테스트용 캐시 초기화."""
    _catalog_manager.reset()


def match_seoul_metro_station(
    station_name: str | None,
    line: str | None = None,
    *,
    catalog: MetroElevatorCatalog | None = None,
) -> StationMatch | None:
    """공개 역 이름 맞추기 함수.

    TMAP 역 이름(예: ``"시청"``, ``"건대입구"``, ``"서울역"``)과
    노선명(예: ``"수도권4호선"``, ``"수도권 2호선"``)을
    서울교통공사 1~8호선 승강기 자료에 매칭한다.
    수인분당선·신분당선·경의중앙선 등 서울교통공사 1~8호선 외 노선은 ``None``을 반환한다.
    """
    active_catalog = catalog if catalog is not None else get_elevator_catalog()
    return active_catalog.match(station_name, line)


# ---------------------------------------------------------------------------
# 후보 판정 · 점수 · 정렬
# ---------------------------------------------------------------------------

def _extract_target_stations(
    legs: list[dict[str, Any]],
) -> tuple[list[StationTarget], int, int]:
    """후보의 legs에서 지하철 대상 역(승차·환승·하차), 도보 구간 수, 역 누락 지하철 구간 수를 추출한다."""
    walk_leg_count = sum(1 for leg in legs if isinstance(leg, dict) and leg.get("mode") == "walk")
    subway_indices = [
        idx for idx, leg in enumerate(legs) if isinstance(leg, dict) and leg.get("mode") == "subway"
    ]
    subway_stops: dict[int, list[str | None]] = {}
    for leg_idx in subway_indices:
        leg = legs[leg_idx]
        raw_stops = leg.get("stops")
        subway_stops[leg_idx] = [
            stop["name"].strip() or None
            if isinstance(stop, dict) and isinstance(stop.get("name"), str) else None
            for stop in (raw_stops if isinstance(raw_stops, list) else [])
        ]

    transfer_from = set()
    transfer_to = set()
    for first, second in zip(subway_indices, subway_indices[1:]):
        arrival = subway_stops[first][-1] if len(subway_stops[first]) > 1 else None
        departure = subway_stops[second][0] if subway_stops[second] else None
        first_line, second_line = legs[first].get("line"), legs[second].get("line")
        if (
            arrival and departure and isinstance(first_line, str) and isinstance(second_line, str)
            and _same_station_complex(arrival, first_line, departure, second_line)
            and all(isinstance(leg, dict) and leg.get("mode") == "walk" for leg in legs[first + 1:second])
        ):
            transfer_from.add(first)
            transfer_to.add(second)

    targets: list[StationTarget] = []
    missing_stop_legs = 0
    for leg_idx, stops in subway_stops.items():
        if len(stops) < 2 or not stops[0] or not stops[-1]:
            missing_stop_legs += 1
        if not stops:
            continue
        raw_line = legs[leg_idx].get("line")
        line = raw_line if isinstance(raw_line, str) and raw_line.strip() else None
        if stops[0]:
            targets.append(StationTarget(
                stops[0], line, "transfer" if leg_idx in transfer_to else "board",
                stops[1] if len(stops) > 1 else None, boarding=True,
            ))
        if len(stops) > 1 and stops[-1]:
            targets.append(StationTarget(
                stops[-1], line, "transfer" if leg_idx in transfer_from else "alight",
                stops[-2], boarding=False,
            ))
    return list(dict.fromkeys(targets)), walk_leg_count, missing_stop_legs


def _station_display_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.endswith("역"):
        return cleaned
    return f"{cleaned}역"


def _alight_elevator_location(station: str, exits: list[str]) -> str:
    station = _station_display_name(station)
    exit_number = next((location for location in exits if _EXIT_NUMBER_RE.fullmatch(location)), None)
    if exit_number:
        return f"{station} {exit_number}"
    location = exits[0]
    if "방면" in location:
        first_direction = next(part.strip() for part in location.split(",") if "방면" in part)
        platform = re.sub(r"방면\s*(?=\d)", "방면 ", first_direction)
        return f"{station} 승강장 {platform} 쪽 엘리베이터"
    return f"{station} 엘리베이터 위치: {location}"


def _compute_score(
    status: AccessibleStatus,
    *,
    transfers: int,
    walk_m: int | None,
    walk_leg_count: int,
) -> int:
    score = STATUS_BASE_SCORE[status]
    if status == "verified" and transfers == 0:
        score += VERIFIED_DIRECT_BONUS
    score -= min(MAX_TRANSFER_PENALTY, max(0, transfers) * TRANSFER_PENALTY)
    if walk_m is None:
        score -= MAX_WALK_PENALTY
    else:
        score -= min(MAX_WALK_PENALTY, round(max(0, walk_m) / WALK_METERS_PER_POINT))
    extra_walk_legs = max(0, walk_leg_count - WALK_LEG_FREE_COUNT)
    score -= min(MAX_WALK_LEG_PENALTY, extra_walk_legs * EXTRA_WALK_LEG_PENALTY)
    if status == "blocked":
        score = min(score, BLOCKED_MAX_SCORE)
    return max(0, min(100, int(score)))


def _build_reason(
    status: AccessibleStatus,
    *,
    has_subway: bool,
    elevator_status: list[dict[str, object]],
    station_notes: list[tuple[StationElevatorStatus, str]],
    transfers: int,
    walk_m: int | None,
    walk_estimated: bool = False,
) -> str:
    if status == "blocked":
        return " · ".join(
            note for kind in ("maintenance", "none")
            if (note := next((reason for state, reason in station_notes if state == kind), None))
        )

    metrics: list[str] = [f"환승 {transfers}번"]
    if walk_m is not None:
        metrics.append(f"도보 {'약 ' if walk_estimated else ''}{walk_m}m")
    metric_text = " · ".join(metrics)

    if not has_subway:
        return f"지하철 구간이 없는 경로예요 · {metric_text} (도보 계단·경사는 확인되지 않았어요)"
    if status == "verified":
        # 하차역에서 사용 가능한 엘리베이터 위치를 함께 안내한다.
        alight_exit = next(
            (
                _alight_elevator_location(str(entry["station"]), entry["exits"])
                for entry in reversed(elevator_status)
                if entry["role"] == "alight" and entry["exits"]
            ),
            None,
        )
        reason = f"이동 편의 정보가 확인된 경로예요 (승·하차역 지상 연결과 이용 승강장) · {metric_text}"
        return f"{reason} · {alight_exit}" if alight_exit else reason
    unknown = next((reason for state, reason in station_notes if state == "unknown"), None)
    if status == "partially_verified":
        reason = "일부 지하철역의 이동 편의 정보가 확인된 경로예요"
    else:
        reason = "지하철 승강기 정보를 확인하지 못한 경로예요"
    return " · ".join(part for part in (reason, unknown, metric_text) if part)


def _match_target(catalog: MetroElevatorCatalog, target: StationTarget) -> StationMatch | None:
    line = target.line
    if not line:
        return None
    if _KRIC_OPERATOR_RE.search(line):
        return catalog.match_kric(target.name, line)
    matched = catalog.match(target.name, line)
    if matched is None:
        return catalog.match_kric(target.name, line)
    if matched.status == "none" and matched.station in _SHARED_STATION_LINES:
        if target.role != "transfer" or not matched.platform_elevators:
            return catalog.match_kric(target.name, line) or matched
    return matched


def _station_verdict(
    target: StationTarget, matched: StationMatch | None,
) -> tuple[StationElevatorStatus, str]:
    if matched is None:
        station = _station_display_name(normalize_station_name(target.name))
        return "unknown", f"{station}({target.line or '노선 미상'})의 승강기 자료를 확인하지 못했어요."

    station = _station_display_name(matched.station)
    if target.role != "transfer":
        if matched.status == "unknown":
            return "unknown", f"{station}({matched.line})은 KRIC에 지상 엘리베이터 기록이 없어 확인하지 못했어요."
        if matched.status == "maintenance":
            return "maintenance", f"{station} 지상 엘리베이터가 점검 중이에요."
        if matched.status == "none":
            shared_lines = _SHARED_STATION_LINES.get(matched.station)
            if shared_lines and not matched.installation_only:
                return "unknown", (
                    f"{station}은 다른 운영사 노선({', '.join(shared_lines)})과 "
                    "같이 쓰는 역이라 지상 엘리베이터를 확인하지 못했어요."
                )
            return "none", f"{station}에 지상 엘리베이터가 없어요."

    if not matched.platform_elevators:
        return "unknown", f"{station}은 역 안 엘리베이터 기록이 없어 승강장까지 확인하지 못했어요."
    neighbor = _direction_key(target.neighbor) if target.neighbor else ""
    if not neighbor or neighbor == _direction_key(target.name):
        return "unknown", f"{station}에서 이용할 승강장 방향을 확인하지 못했어요."
    platform = [
        ev for ev in matched.platform_elevators
        if ev.island_platform or (
            neighbor in ev.directions if target.boarding else any(name != neighbor for name in ev.directions)
        )
    ]
    if not platform:
        return "unknown", f"{station}에서 이용할 승강장 방향의 엘리베이터 기록을 확인하지 못했어요."
    if not any(ev.available for ev in platform):
        return "maintenance", f"{station}에서 이용할 승강장 엘리베이터가 점검 중이에요."
    if target.role != "transfer" and matched.shared_ground_line:
        return "available", f"{station} 지상 연결은 {matched.shared_ground_line} 엘리베이터 기록을 사용했어요."
    return "available", ""


def evaluate_candidate_accessibility(
    candidate: dict[str, object],
    *,
    catalog: MetroElevatorCatalog | None = None,
    walk_estimated: bool = False,
) -> dict[str, object]:
    """단일 경로 후보의 이동 편의 칸 5개를 계산해 새 dict로 반환한다(원본 미변경).

    ``walk_estimated``가 참이면(카카오처럼 첫·끝 도보를 추정한 공급원) 이유 문장의 도보 거리에 "약"을 붙인다.
    """
    active_catalog = catalog if catalog is not None else get_elevator_catalog()
    raw_legs = candidate.get("legs")
    legs = raw_legs if isinstance(raw_legs, list) else []
    targets, walk_leg_count, missing_stop_legs = _extract_target_stations(legs)
    has_subway = bool(targets) or missing_stop_legs > 0

    elevator_status: list[dict[str, object]] = []
    unverified_segments: list[dict[str, str]] = [dict(_WALK_UNVERIFIED_ITEM)]
    station_notes: list[tuple[StationElevatorStatus, str]] = []
    used_kric = False

    if not has_subway:
        accessible_status: AccessibleStatus = "partially_verified"
        unverified_segments.append(dict(_NO_SUBWAY_UNVERIFIED_ITEM))
    else:
        for target in targets:
            matched = _match_target(active_catalog, target)
            status, note = _station_verdict(target, matched)
            elevator_status.append({
                "station": matched.station if matched else normalize_station_name(target.name),
                "line": matched.line if matched else target.line or "노선 미상",
                "role": target.role,
                "status": status,
                "exits": list(matched.exits) if matched else [],
                "maintenance_exits": list(matched.maintenance_exits) if matched else [],
            })
            if matched and matched.installation_only:
                used_kric = True
            if note:
                station_notes.append((status, note))
            if status == "unknown":
                unverified_segments.append({"type": "subway_station", "reason": note})

        if missing_stop_legs:
            note = "지하철 구간의 승·하차역 정보가 없어 승강기를 확인하지 못했어요."
            station_notes.append(("unknown", note))
            unverified_segments.append({"type": "subway_station", "reason": note})

        statuses = [str(entry["status"]) for entry in elevator_status]
        if any(st in ("none", "maintenance") for st in statuses):
            accessible_status = "blocked"
        elif statuses and missing_stop_legs == 0 and all(st == "available" for st in statuses):
            accessible_status = "verified"
        elif any(st == "available" for st in statuses):
            accessible_status = "partially_verified"
        else:
            accessible_status = "unverified"

    raw_transfers = candidate.get("transfers")
    transfers = int(raw_transfers) if isinstance(raw_transfers, (int, float)) else 0
    raw_walk = candidate.get("walk_m")
    walk_m = int(raw_walk) if isinstance(raw_walk, (int, float)) else None

    score = _compute_score(
        accessible_status,
        transfers=transfers,
        walk_m=walk_m,
        walk_leg_count=walk_leg_count,
    )
    reason = _build_reason(
        accessible_status,
        has_subway=has_subway,
        elevator_status=elevator_status,
        station_notes=station_notes,
        transfers=transfers,
        walk_m=walk_m,
        walk_estimated=walk_estimated,
    )
    shared_ground_notes = dict.fromkeys(note for status, note in station_notes if status == "available")
    if shared_ground_notes:
        reason = " · ".join((reason, *shared_ground_notes))
    if used_kric:
        reason = f"{reason} · KRIC {_KRIC_INSTALLATION_NOTICE}"

    return {
        **candidate,
        "accessible_status": accessible_status,
        "elevator_status": elevator_status,
        "unverified_segments": unverified_segments,
        "accessibility_score": score,
        "accessibility_reason": reason,
    }


def attach_accessibility(
    candidates: list[dict[str, object]],
    *,
    catalog: MetroElevatorCatalog | None = None,
    walk_estimated: bool = False,
) -> list[dict[str, object]]:
    """후보 목록 전체에 이동 편의 판정 칸 5개를 붙인다(저장된 예전 결과도 재계산)."""
    active_catalog = catalog if catalog is not None else get_elevator_catalog()
    return [
        evaluate_candidate_accessibility(candidate, catalog=active_catalog, walk_estimated=walk_estimated)
        for candidate in candidates
    ]


_STATUS_SORT_ORDER: dict[str, int] = {
    "verified": 0,
    "partially_verified": 1,
    "unverified": 2,
    "blocked": 3,
}


def rank_accessible_candidates(candidates: list[dict[str, object]]) -> list[dict[str, object]]:
    """이동 편한 경로(``route_preference='accessible'``) 기준으로 후보를 정렬한다.

    1. ``blocked`` 후보는 빼지 않고 항상 맨 뒤로 보낸다.
    2. 상태 우선순위: ``verified`` → ``partially_verified`` → ``unverified`` → ``blocked``.
    3. 같은 상태 안에서는 ``accessibility_score`` 내림차순.
    4. 동점이면 ``transfers`` → ``walk_m`` → ``duration_min`` 오름차순.
    """
    enriched = [
        candidate if "accessibility_score" in candidate and "accessible_status" in candidate
        else evaluate_candidate_accessibility(candidate)
        for candidate in candidates
    ]

    def _sort_key(candidate: dict[str, object]) -> tuple[int, int, float, float, float, float]:
        status = str(candidate.get("accessible_status") or "")
        blocked_flag = 1 if status == "blocked" else 0
        status_rank = _STATUS_SORT_ORDER.get(status, _STATUS_SORT_ORDER["unverified"])
        raw_score = candidate.get("accessibility_score")
        score = float(raw_score) if isinstance(raw_score, (int, float)) else -1.0
        transfers = candidate.get("transfers")
        walk_m = candidate.get("walk_m")
        duration = candidate.get("duration_min")
        return (
            blocked_flag,
            status_rank,
            -score,
            float(transfers) if isinstance(transfers, (int, float)) else inf,
            float(walk_m) if isinstance(walk_m, (int, float)) else inf,
            float(duration) if isinstance(duration, (int, float)) else inf,
        )

    return sorted(enriched, key=_sort_key)


def accessibility_notices(candidates: list[dict[str, object]], preference: str) -> list[str]:
    """``route_preference='accessible'``일 때 최상위 ``notices``에 붙일 출처·경고 문구."""
    if preference != "accessible":
        return []
    notices = [ACCESSIBILITY_SOURCE_NOTICE]
    if any(candidate.get("accessible_status") == "blocked" for candidate in candidates):
        notices.append(BLOCKED_CANDIDATE_NOTICE)
    return notices
