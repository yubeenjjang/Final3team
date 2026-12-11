"""Historical subway onboard reference, separate from live station crowding.

The 2026 Q3 Seoul Metro file reports 30-minute station-pass averages. A
boarding-station value is never treated as whole-leg or current-train evidence.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

SOURCE = "seoul_metro_2026_q3_historical"
FILE = Path(__file__).resolve().parents[1] / "data" / "seoul_metro_onboard_20260930.csv"
DIRECTIONS = {"상선", "하선", "내선", "외선"}
KST = timezone(timedelta(hours=9))


@lru_cache(maxsize=1)
def _rows() -> dict[tuple[str, str, str, str], list[dict[str, str]]]:
    """Keep duplicate names visible so branched stations fail closed locally."""
    with FILE.open(encoding="cp949", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or reader.fieldnames[:5] != ["구분", "호선", "역번호", "역명", "상하구분"]:
            raise ValueError("invalid_subway_onboard_header")
        rows: dict[tuple[str, str, str, str], list[dict[str, str]]] = defaultdict(list)
        for row in reader:
            key = (row["구분"], row["호선"], row["역명"], row["상하구분"])
            rows[key].append(row)
    return dict(rows)


def _day_kind(moment: datetime) -> str:
    return "토요일" if moment.weekday() == 5 else "일요일" if moment.weekday() == 6 else "평일"


def _time_column(moment: datetime) -> str | None:
    minutes = moment.hour * 60 + moment.minute
    if minutes < 60:
        minutes += 24 * 60
    if not 330 <= minutes < 1500:
        return None
    start = 330 + ((minutes - 330) // 30) * 30
    hour, minute = divmod(start, 60)
    return f"{hour % 24}시{minute:02d}분"


def evaluate_leg(leg: Mapping[str, Any], index: int) -> dict[str, Any]:
    base: dict[str, Any] = {"leg_index": index, "source": SOURCE, "kind": "historical_30min_station_average",
                            "included_in_score": False, "whole_leg_observed": False, "value_pct": None}
    line = leg.get("line")
    if not isinstance(line, str) or line not in {f"{number}호선" for number in range(1, 9)}:
        return {**base, "status": "unsupported", "reason": "line_not_in_1_to_8"}
    stops = leg.get("stops")
    if not isinstance(stops, list) or len(stops) < 2 or not all(isinstance(s, Mapping) and isinstance(s.get("name"), str) for s in (stops[0], stops[-1])):
        return {**base, "status": "unmatched", "reason": "missing_board_or_alight_station"}
    if stops[0]["name"] == stops[-1]["name"]:
        return {**base, "status": "unmatched", "reason": "same_board_and_alight_station"}
    direction = leg.get("onboard_direction")
    if direction not in DIRECTIONS:
        return {**base, "status": "unmatched", "reason": "missing_verified_direction"}
    raw_time = leg.get("boarding_at")
    try:
        moment = datetime.fromisoformat(raw_time) if isinstance(raw_time, str) else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        return {**base, "status": "unmatched", "reason": "missing_verified_boarding_time"}
    moment = moment.astimezone(KST)
    if leg.get("holiday_status") == "unknown":
        return {**base, "status": "unmatched", "reason": "holiday_day_kind_unknown"}
    column = _time_column(moment)
    if column is None:
        return {**base, "status": "unmatched", "reason": "outside_published_time_slots"}
    try:
        rows = _rows()
    except (OSError, ValueError, UnicodeError):
        return {**base, "status": "unavailable", "reason": "source_file_unavailable"}
    service_day = moment - timedelta(days=1) if moment.hour == 0 else moment
    day = _day_kind(service_day)
    board_rows = rows.get((day, line, stops[0]["name"], direction), [])
    alight_rows = rows.get((day, line, stops[-1]["name"], direction), [])
    if not board_rows or not alight_rows:
        return {**base, "status": "unmatched", "reason": "station_or_direction_not_in_source"}
    if len(board_rows) != 1 or len(alight_rows) != 1:
        return {**base, "status": "unmatched", "reason": "ambiguous_station_name"}
    try:
        value = float(board_rows[0][column])
    except (KeyError, TypeError, ValueError):
        return {**base, "status": "unavailable", "reason": "source_value_missing"}
    if value <= 0:
        return {**base, "status": "unavailable", "reason": "source_value_invalid"}
    # This is the historical average at boarding station only; no segment
    # exposure or direction/order assertion is made from one row.
    return {**base, "status": "partial", "reason": "boarding_station_only",
            "value_pct": value, "board_station": stops[0]["name"], "alight_station": stops[-1]["name"],
            "direction": direction, "day_kind": day, "time_slot": column}


def route_reference(candidate: Mapping[str, Any]) -> dict[str, Any]:
    legs = [evaluate_leg(leg, index) for index, leg in enumerate(candidate.get("legs") or [])
            if isinstance(leg, Mapping) and leg.get("mode") == "subway"]
    return {"source": SOURCE, "status": "not_applicable" if not legs else
            "partial" if any(leg["status"] == "partial" for leg in legs) else "unobserved",
            "kind": "historical_30min_station_average", "included_in_score": False,
            "whole_route_observed": False, "legs": legs, "external_api_calls": 0}
