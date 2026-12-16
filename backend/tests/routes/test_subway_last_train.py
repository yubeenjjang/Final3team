import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx2
import pytest

from api.providers import subway_last_train, transit_arrivals
from api.providers.route_base import KST
from api.schemas.festival_info import TransitArrival
from api.services import bus_crowding

_STATIONS = "SearchSTNBySubwayLineInfo"
_TIMETABLE = "SearchLastTrainTimeByIDService"
_KEY = "synthetic-open-key"
_STATION_ROWS = [
    {"STATION_CD": "0222", "STATION_NM": "강남역(부역명)", "LINE_NUM": "02호선", "FR_CODE": "222"},
    {"STATION_CD": "D07", "STATION_NM": "강남", "LINE_NUM": "신분당선", "FR_CODE": "D07"},
]


def _response(service, rows=(), *, code="INFO-000"):
    return httpx2.Response(200, json={service: {
        "RESULT": {"CODE": code}, "list_total_count": 239 if service == _TIMETABLE else 799, "row": list(rows),
    }})


def _timetable(query):
    station, week, direction = query
    row = {"STATION_CD": station, "WEEK_TAG": week, "INOUT_TAG": direction}
    rows = [
        {**row, "SUBWAYENAME": destination, "LEFTTIME": time}
        for destination, time in [
            ("홍대입구", "24:21:30"), ("서울대입구", "24:40:30"), ("성수", "23:59:30"),
            ("신도림", "24:33:30"), ("서울대입구", "24:46:30"), ("시각 오류", "24:99:30"),
        ]
    ]
    return _response(_TIMETABLE, [
        *rows, {**row, "INOUT_TAG": "2" if direction == "1" else "1", "LEFTTIME": "25:00:00", "SUBWAYENAME": "반대"},
    ])


@pytest.fixture
def supplier(monkeypatch):
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", _KEY)
    monkeypatch.setenv("SEOUL_SUBWAY_API_KEY", "synthetic-realtime-key")
    monkeypatch.setenv("TRANSIT_PROVIDER", "real")

    def setup(now, *, station_rows=_STATION_ROWS, timetable=_timetable):
        calls = []

        async def respond(request):
            key, fmt, service, start, end, *query = request.url.path.strip("/").split("/")
            assert key == _KEY and fmt == "json" and start == "1"
            calls.append((service, end, *query))
            await asyncio.sleep(0)
            if service == _STATIONS:
                return _response(service, station_rows)
            assert service == _TIMETABLE
            return timetable(query)

        initial = now[0]
        client = subway_last_train.SubwayLastTrain(
            transport=httpx2.MockTransport(respond), now=lambda: now[0],
            clock=lambda: (now[0] - initial).total_seconds(),
        )
        monkeypatch.setattr(subway_last_train, "get_client", lambda: client)
        return client, calls

    return setup


def _selection(direction, monkeypatch, *, provider="tmap", line="수도권 2호선(내선)", lat=37.49, next_station="역삼"):
    train = transit_arrivals.SubwayTrain(
        TransitArrival(line="1002", direction=direction, is_last=True), next_station, 1,
    )
    realtime = AsyncMock(return_value=[train] if direction else [])
    monkeypatch.setattr(bus_crowding, "_subway_trains", realtime)
    candidate = {"candidate_id": "c1", "legs": [{
        "mode": "subway", "line": line,
        "stops": [{"name": "강남역 (2호선)", "lat": lat, "lng": 127.03}, {"name": "역삼역"}],
    }]}
    return {"route_status": "ready", "provider": provider, "route_candidates": [candidate]}, realtime


async def _boarding(body):
    result = await bus_crowding.selected_candidate(body, "c1", None)
    assert result["route_status"] == "ready"
    evidence = result["route_candidates"][0]["mode_evidence"]
    assert evidence["bus_crowding"] == {"status": "unsupported"}
    return evidence["boarding_info"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("direction", "tag", "day", "hour", "day_type", "week_tag"), [
    ("상행", "1", 18, 23, "weekday", "1"), ("내선", "1", 19, 3, "weekday", "1"),
    ("하행", "2", 19, 4, "saturday", "2"), ("외선", "2", 20, 4, "holiday", "3"),
    ("상행", "1", 21, 0, "holiday", "3"),
])
async def test_selected_subway_last_train_uses_realtime_direction_and_service_day(
    monkeypatch, supplier, direction, tag, day, hour, day_type, week_tag,
):
    utc = datetime(2026, 12, day, hour, tzinfo=KST).astimezone(timezone.utc)
    _, calls = supplier([utc])
    body, realtime = _selection(direction, monkeypatch)
    boarding = await _boarding(body)
    assert boarding == {"status": "available", "is_mock": False, "legs": [{
        "leg_index": 0, "mode": "subway", "status": "available", "source": "seoul_subway_realtime",
        "arrivals": [{"arrival_order": 1, "is_last": True}], "last_service": {
            "status": "available", "source": subway_last_train.SOURCE, "day_type": day_type, "departures": [
                {"departs_at": "00:46", "next_day": True, "destination": "서울대입구"},
                {"departs_at": "00:33", "next_day": True, "destination": "신도림"},
                {"departs_at": "00:21", "next_day": True, "destination": "홍대입구"},
            ],
        },
    }]}
    realtime.assert_awaited_once_with("강남")
    assert calls == [(_STATIONS, "1000"), (_TIMETABLE, "50", "0222", week_tag, tag)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "status", "call_count"), [
    ("missing_key", "unknown", 0), ("unmatched_train", "unknown", 0), ("no_realtime", "unknown", 0),
    ("invalid_direction", "unknown", 0), ("wrong_station_line", "unknown", 1), ("ambiguous_code", "unknown", 1),
    ("no_timetable", "unknown", 2), ("timeout", "unknown", 2), ("kakao", "unsupported", 0),
    ("outside_seoul", "unsupported", 0),
])
async def test_last_service_failure_keeps_boarding_unchanged(monkeypatch, supplier, failure, status, call_count):
    def timetable(query):
        if failure == "timeout":
            raise httpx2.ReadTimeout("synthetic timeout")
        return _response(_TIMETABLE, code="INFO-200")

    stations = _STATION_ROWS
    if failure == "wrong_station_line":
        stations = [_STATION_ROWS[1]]
    if failure == "ambiguous_code":
        stations = [*stations, {**stations[0], "STATION_CD": "0223"}]
    _, calls = supplier([datetime(2026, 12, 19, 22, tzinfo=KST)], station_rows=stations, timetable=timetable)
    if failure == "missing_key":
        monkeypatch.delenv("SEOUL_OPEN_API_KEY")
    body, realtime = _selection(
        {"no_realtime": None, "invalid_direction": "미확인"}.get(failure, "상행"), monkeypatch,
        provider="kakao" if failure == "kakao" else "tmap", lat=35.1 if failure == "outside_seoul" else 37.49,
        next_station="다른역" if failure == "unmatched_train" else "역삼",
    )
    result = await _boarding(body)
    realtime.assert_awaited_once_with("강남")
    assert len(calls) == call_count
    leg = result["legs"][0]
    assert leg["last_service"] == {
        "status": status, "source": subway_last_train.SOURCE, "day_type": "saturday", "departures": [],
    }
    if failure in {"unmatched_train", "no_realtime"}:
        assert result["status"] == leg["status"] == "unknown" and leg["arrivals"] == []
    else:
        assert result["status"] == leg["status"] == "available"
        assert leg["arrivals"] == [{"arrival_order": 1, "is_last": True}]


@pytest.mark.asyncio
async def test_station_and_timetable_caches_deduplicate_and_expire_at_four(supplier):
    now = [datetime(2026, 12, 15, 3, 59, 0, tzinfo=KST)]
    client, calls = supplier(now)

    async def lookup(direction="내선", line="2호선"):
        return await client.departures("강남", line, direction, subway_last_train.service_day(now[0]))

    first, duplicate = await asyncio.gather(lookup(), lookup())
    assert first == duplicate and first[0].departs_at == "00:46"
    now[0] += timedelta(seconds=59)
    assert await lookup() == first and len(calls) == 2
    assert await lookup("외선") == first and len(calls) == 3
    assert await lookup(line="신분당선") == first and calls[-1] == (_TIMETABLE, "50", "D07", "1", "1")
    now[0] += timedelta(seconds=1)
    assert await lookup() == first
    assert calls == [
        (_STATIONS, "1000"), (_TIMETABLE, "50", "0222", "1", "1"), (_TIMETABLE, "50", "0222", "1", "2"),
        (_TIMETABLE, "50", "D07", "1", "1"), (_STATIONS, "1000"), (_TIMETABLE, "50", "0222", "1", "1"),
    ]
