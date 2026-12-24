"""서울 열린데이터의 지하철 역 코드와 막차 시간표를 운행일별로 조회한다."""

import asyncio
import os
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import lru_cache
from time import monotonic
from typing import Any
from urllib.parse import quote

import httpx2

from api.services.site_metrics import measure_provider

from api.providers.festival_source import FestivalSourceError, MemorySourceCache
from api.providers.route_base import KST, as_kst, private_transport_logs
from api.providers.transit_arrivals import SERVICE_DAY_START, LastDeparture, subway_station_key
from api.providers.transit_arrivals import service_day as service_day
from api.services.metro_accessibility import normalize_station_name

SOURCE = "seoul_subway_last_train"
TIMEOUT_S = 3
_BASE = "http://openapi.seoul.go.kr:8088"
_STATIONS = "SearchSTNBySubwayLineInfo"
_TIMETABLE = "SearchLastTrainTimeByIDService"
_WEEK_TAG = {"weekday": "1", "saturday": "2", "holiday": "3"}
_DIRECTION_TAG = {"상행": "1", "내선": "1", "하행": "2", "외선": "2"}
# 갱신 기준은 우주항공청 연도별 월력요항과 「관공서의 공휴일에 관한 규정」이다.
# 다음 해 월력요항 발표 또는 공휴일 변경 고시 때 대체·임시공휴일을 포함해 날짜를 갱신한다.
_PUBLIC_HOLIDAYS = frozenset({
    date(2026, 12, 25),  # 성탄절
    date(2027, 1, 1),  # 신정
    date(2027, 2, 5), date(2027, 2, 6), date(2027, 2, 7), date(2027, 2, 8),  # 설·대체
    date(2027, 3, 1),  # 삼일절
    date(2027, 5, 1), date(2027, 5, 3),  # 노동절·대체
    date(2027, 5, 5),  # 어린이날
    date(2027, 5, 13),  # 부처님오신날
    date(2027, 6, 6),  # 현충일
    date(2027, 7, 17), date(2027, 7, 19),  # 제헌절·대체
    date(2027, 8, 15), date(2027, 8, 16),  # 광복절·대체
    date(2027, 9, 14), date(2027, 9, 15), date(2027, 9, 16),  # 추석
    date(2027, 10, 3), date(2027, 10, 4),  # 개천절·대체
    date(2027, 10, 9), date(2027, 10, 11),  # 한글날·대체
    date(2027, 12, 25), date(2027, 12, 27),  # 성탄절·대체
})


def day_type(day: date) -> str:
    if day in _PUBLIC_HOLIDAYS:
        return "holiday"
    return {5: "saturday", 6: "holiday"}.get(day.weekday(), "weekday")


def _line_key(value: Any) -> str:
    line = re.sub(r"^(?:수도권|서울|지하철|도시철도)+", "", normalize_station_name(value).casefold())
    return re.sub(r"^0+(?=[0-9]+호선$)", "", line)


def _station_codes(rows: list[dict[str, Any]]) -> dict[tuple[str, str], set[str]]:
    codes: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        name = subway_station_key(normalize_station_name(row.get("STATION_NM")))
        line = _line_key(row.get("LINE_NUM"))
        code = row.get("STATION_CD")
        if name and line and isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9]+", code.strip()):
            codes.setdefault((name, line), set()).add(code.strip())
    if rows and not codes:
        raise FestivalSourceError()
    return codes


def _departures(
    rows: list[dict[str, Any]], code: str, week_tag: str, direction_tag: str,
) -> tuple[LastDeparture, ...]:
    timed = []
    for row in rows:
        if (row.get("STATION_CD"), row.get("WEEK_TAG"), row.get("INOUT_TAG")) != (code, week_tag, direction_tag):
            continue
        departure, destination = row.get("LEFTTIME"), row.get("SUBWAYENAME")
        match = re.fullmatch(r"([0-9]{2}):([0-9]{2}):([0-9]{2})", departure.strip()) if isinstance(departure, str) else None
        if not match or not isinstance(destination, str) or not destination.strip():
            continue
        hour, minute, second = map(int, match.groups())
        if hour < 48 and minute < 60 and second < 60:
            timed.append((hour * 3600 + minute * 60 + second, LastDeparture.from_service_time(
                hour, minute, destination.strip(),
            )))
    if rows and not timed:
        raise FestivalSourceError()

    latest: dict[str | None, LastDeparture] = {}
    for _, departure in sorted(timed, key=lambda item: item[0], reverse=True):
        latest.setdefault(departure.destination, departure)
        if len(latest) == 3:
            break
    return tuple(latest.values())


class SubwayLastTrain:
    def __init__(
        self, *, transport: httpx2.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(KST), clock: Callable[[], float] = monotonic,
    ) -> None:
        self.now = now
        self._transport = transport
        self._stations = MemorySourceCache(clock)
        # 방향별로 캐시의 크기 한도를 적용해 각 방향의 전체 역을 담을 수 있다.
        self._timetables = {tag: MemorySourceCache(clock) for tag in ("1", "2")}

    async def departures(
        self, station: str, line: str, direction: str | None, day: date,
    ) -> tuple[LastDeparture, ...]:
        key = os.environ.get("SEOUL_OPEN_API_KEY", "").strip()
        direction_tag = _DIRECTION_TAG.get(direction or "")
        if not key or direction_tag is None:
            return ()
        expires = datetime.combine(day + timedelta(days=1), SERVICE_DAY_START, KST)
        day_key = day.isoformat()

        async def load_stations() -> dict[tuple[str, str], set[str]]:
            return _station_codes(await self._rows(key, _STATIONS, "1/1000/"))

        try:
            codes = await self._stations.cached(
                _STATIONS, day_key, (expires - as_kst(self.now())).total_seconds(), load_stations,
            )
        except FestivalSourceError:
            return ()
        matches = codes.get((station, _line_key(line)), set())
        if len(matches) != 1:
            return ()
        code, = matches
        week_tag = _WEEK_TAG[day_type(day)]

        async def load_timetable() -> tuple[LastDeparture, ...]:
            rows = await self._rows(key, _TIMETABLE, f"1/50/{code}/{week_tag}/{direction_tag}/")
            return _departures(rows, code, week_tag, direction_tag)

        try:
            return await self._timetables[direction_tag].cached(
                _TIMETABLE, f"{day_key}/{code}/{week_tag}", (expires - as_kst(self.now())).total_seconds(), load_timetable,
            )
        except FestivalSourceError:
            return ()

    async def _rows(self, key: str, service: str, path: str) -> list[dict[str, Any]]:
        url = f"{_BASE}/{quote(key, safe='')}/json/{service}/{path}"
        try:
            with private_transport_logs():
                async with asyncio.timeout(TIMEOUT_S):
                    async with httpx2.AsyncClient(transport=self._transport, trust_env=False, timeout=TIMEOUT_S) as http:
                        with measure_provider("seoul_subway"):
                            response = await http.get(url, follow_redirects=False)
            if response.status_code != 200:
                raise FestivalSourceError(http=True)
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError
            code = payload.get(service, payload)["RESULT"]["CODE"]
            if code == "INFO-200":
                return []
            if code != "INFO-000":
                raise FestivalSourceError()
            rows = payload[service]["row"]
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError
            return rows
        except (TimeoutError, httpx2.RequestError, httpx2.InvalidURL):
            raise FestivalSourceError(http=True) from None
        except (ValueError, TypeError, KeyError):
            raise FestivalSourceError() from None


@lru_cache(maxsize=1)
def get_client() -> SubwayLastTrain:
    return SubwayLastTrain()
