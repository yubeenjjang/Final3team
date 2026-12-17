"""Historical subway onboard reference, separate from live station crowding.

The 2026 Q3 Seoul Metro file reports 30-minute station-pass averages. A
boarding-station value is never treated as whole-leg or current-train evidence.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from api.services.metro_station_access import _name, load_stations, match_station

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


@lru_cache(maxsize=1)
def _direction_pairs():
    path = FILE.with_name("subway_direction_pairs_250930.csv")
    with path.open(encoding="utf-8", newline="") as stream:
        pairs = {(r["line"], r["board"], r["next"]): r["direction"] for r in csv.DictReader(stream)}
    try:
        with FILE.with_name("subway_direction_pairs_57_250930.csv").open(encoding="utf8", newline="") as stream:
            extra = {(r["line"], r["board"], r["next"]): r["direction"] for r in csv.DictReader(stream)
                     if r["line"] in {"5호선", "7호선"}}
    except (OSError, KeyError, UnicodeError, csv.Error):
        return pairs
    reverse = {"상선": "하선", "하선": "상선"}
    pairs.update({(line,a,b): d for (line,a,b),d in extra.items()
                  if d in reverse and extra.get((line,b,a)) == reverse[d]})
    return pairs


@lru_cache(maxsize=1)
def _station_aliases() -> dict[tuple[str, str], str]:
    """Accept only an exact master label with the same unique line/code in Q3."""
    codes = defaultdict(set)
    for (_, line, name, _), rows in _rows().items():
        codes[line, name].update(row["역번호"] for row in rows)
    masters = defaultdict(list)
    for station in load_stations():
        masters[station["line"], station["name"]].append(station["station_id"].lstrip("0"))
    aliases = {}
    for (line, full), ids in masters.items():
        if len(ids) != 1 or (line, full) in codes or not re.fullmatch(r"[^()]+\([^()]+\)", full):
            continue
        short = full.partition("(")[0]
        if codes[line, short] == set(ids):
            aliases[line, full] = short
    # Q3 distinguishes the underground Sinchon station from its namesake.
    if (len(masters["2호선", "신촌"]) == 1 and
            codes["2호선", "신촌(지하)"] == set(masters["2호선", "신촌"]) and
            not codes["2호선", "신촌"]):
        aliases["2호선", "신촌"] = "신촌(지하)"
    return aliases


@lru_cache(maxsize=1)
def _verified_code_names():
    master = {(station["line"], station["station_id"].lstrip("0")): station["name"]
              for station in load_stations()}
    q3 = defaultdict(set)
    for (_, line, name, _), rows in _rows().items():
        for row in rows:
            q3[(line, row["역번호"].lstrip("0"))].add(name)
    return {key: (master[key], next(iter(names))) for key, names in q3.items()
            if key in master and len(names) == 1}


def prewarm_subway_reference() -> None:
    """Load local Q3 rows and direction indexes before an A04 request."""
    _rows()
    _direction_pairs()
    _station_aliases()
    _verified_code_names()


def _station_names(line, stops):
    names = [s.get("name") if isinstance(s, Mapping) else None for s in stops]
    try:
        bridge = _verified_code_names()
        for index, stop in enumerate(stops):
            if not isinstance(stop, Mapping) or stop.get("station_id_verified") is not True:
                continue
            code = stop.get("station_id")
            if not isinstance(code, str):
                continue
            known = bridge.get((line, code.lstrip("0")))
            if known and _name(stop.get("name")) == _name(known[0]):
                names[index] = known[1]
    except (OSError, ValueError, UnicodeError, KeyError, csv.Error):
        pass
    if not any(isinstance(name, str) and ("(" in name or name == "신촌") for name in names):
        return names
    try:
        aliases = _station_aliases()
    except (OSError, ValueError, UnicodeError, KeyError):
        return names
    return [aliases.get((line, name), name) if isinstance(name, str) else None for name in names]


def _verified_endpoints(leg, line, stops):
    """Bind only unique official name/line/coordinate matches without mutation."""
    path = leg.get("path")
    bound = [dict(stop) if isinstance(stop, Mapping) else stop for stop in stops]
    for index, side in ((0, 0), (-1, -1)):
        stop = bound[index]
        if not isinstance(stop, dict) or stop.get("station_id_verified") is True:
            continue
        probe = dict(stop)
        if not isinstance(probe.get("lat"), (int, float)) or not isinstance(probe.get("lng"), (int, float)):
            endpoint = path[side] if isinstance(path, list) and path else None
            if not isinstance(endpoint, (list, tuple)) or len(endpoint) != 2:
                continue
            probe["lat"], probe["lng"] = endpoint
        matched = match_station(probe, line)
        if matched.get("status") == "matched":
            stop["station_id"] = matched["station_id"]
            stop["station_id_verified"] = True
    return bound


def _ordered_direction(line, names):
    if any(not isinstance(name, str) for name in names) or len(set(names)) != len(names):
        return None
    directions = {_direction_pairs().get((line, a, b)) for a, b in zip(names, names[1:])}
    return directions.pop() if len(directions) == 1 else None


def _unique_linear_direction(line, names):
    """Infer skipped stops only on verified non-circular, non-branch links."""
    if line not in {"1호선", "3호선", "4호선", "5호선", "7호선", "8호선"}:
        return None
    if len(names) < 2 or any(not isinstance(name, str) for name in names) or len(set(names)) != len(names):
        return None
    pairs = _direction_pairs()
    graph = {direction: defaultdict(set) for direction in ("상선", "하선")}
    for (row_line, start, end), direction in pairs.items():
        if row_line == line and direction in graph:
            graph[direction][start].add(end)
    def reachable(adjacency, start, end):
        pending, seen = [start], {start}
        while pending:
            for next_name in adjacency.get(pending.pop(), ()):
                if next_name == end:
                    return True
                if next_name not in seen:
                    seen.add(next_name)
                    pending.append(next_name)
        return False
    possible = {direction for direction, adjacency in graph.items()
                if all(reachable(adjacency, a, b) for a, b in zip(names, names[1:]))}
    return next(iter(possible)) if len(possible) == 1 else None


def _line5_sequence_issue(names: list, pairs: Mapping) -> str:
    if len(names) < 2 or any(not isinstance(name, str) or not name for name in names):
        return "stop_names_missing"
    if len(set(names)) != len(names):
        return "repeated_stop"
    # The master includes stations whose adjacent pairs were withheld from the table.
    aliases = _station_aliases()
    known = {aliases.get(("5호선", row["name"]), row["name"])
             for row in load_stations() if row["line"] == "5호선"}
    if any(name not in known for name in names):
        return "unmatched_station_label"
    graph = {direction: defaultdict(set) for direction in ("상선", "하선")}
    for (line, a, b), direction in pairs.items():
        if line == "5호선" and direction in graph:
            graph[direction][a].add(b)

    def reachable(adjacency, start, end):
        pending, seen = [start], {start}
        while pending:
            for neighbor in adjacency.get(pending.pop(), ()):
                if neighbor == end:
                    return True
                if neighbor not in seen:
                    pending.append(neighbor)
                    seen.add(neighbor)
        return False

    # These labels describe the evidence in the table, not supplier behavior.
    possible = [{direction for direction, adjacency in graph.items() if reachable(adjacency, a, b)}
                for a, b in zip(names, names[1:])]
    if any(not directions for directions in possible):
        return "unverified_adjacency_or_branch"
    if not set.intersection(*possible):
        return "inconsistent_stop_order"
    return "intermediate_stops_not_in_array"


def _moment(raw):
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw)
        return value.astimezone(KST) if value.tzinfo else None
    except ValueError:
        return None


def _slots(row, columns):
    result = []
    for column in columns:
        try:
            value = float(row[column])
        except (KeyError, TypeError, ValueError):
            value = 0
        result.append({"time_slot": column, "value_pct": value if 0 < value < float("inf") else None})
    return result


def _station_context(line, board, alight):
    """Station-only comparison. Never assign a direction or boarding window."""
    directions = ("내선", "외선") if line == "2호선" else ("상선", "하선")
    days = ("평일", "토요일", "일요일")
    try:
        rows = _rows()
        codes = set()
        for station in (board, alight):
            ids = set()
            for direction in directions:
                for day in days:
                    matches = rows.get((day, line, station, direction), [])
                    if len(matches) != 1 or not matches[0].get("역번호"):
                        return {}
                    ids.add(matches[0]["역번호"])
            if len(ids) != 1 or ids & codes:
                return {}
            codes.update(ids)
        comparisons = []
        for direction in directions:
            profiles = []
            for day in days:
                row = rows[day, line, board, direction][0]
                slots = _slots(row, list(row)[5:])
                if not any(slot["value_pct"] is not None for slot in slots):
                    return {}
                profiles.append({"day_kind": day, "slots": slots})
            comparisons.append({"direction": direction, "profiles": profiles})
        return {"board_station": board, "station_directions": comparisons}
    except (OSError, ValueError, KeyError, csv.Error):
        return {}


def evaluate_leg(leg: Mapping[str, Any], index: int) -> dict[str, Any]:
    base = {"leg_index": index, "source": SOURCE, "kind": "historical_30min_station_average",
            "included_in_score": False, "whole_leg_observed": False, "value_pct": None}
    label = leg.get("line")
    match = re.fullmatch(r"(?:수도권\s*|서울\s*)?([1-8]호선)(?:\s*\((상선|하선|내선|외선)\))?", label) if isinstance(label, str) else None
    if not match:
        return {**base, "status": "unsupported", "reason": "line_not_in_1_to_8"}
    line, label_direction = match.groups()
    stops = leg.get("stops")
    if not isinstance(stops, list) or len(stops) < 2 or not all(
        isinstance(stop, Mapping) and isinstance(stop.get("name"), str) and stop["name"]
        for stop in (stops[0], stops[-1])
    ):
        return {**base, "status": "unmatched", "reason": "missing_board_or_alight_station"}
    stops = _verified_endpoints(leg, line, stops)
    names = _station_names(line, stops)
    board, alight = names[0], names[-1]
    if board == alight:
        return {**base, "status": "unmatched", "reason": "same_board_and_alight_station"}
    explicit_direction = leg.get("onboard_direction")
    try:
        ordered = _ordered_direction(line, names)
        verified_endpoints = (len(stops) == 2 and all(
            isinstance(stop, Mapping) and stop.get("station_id_verified") is True
            for stop in stops))
        reachable_direction = _unique_linear_direction(line, names) if ordered is None and verified_endpoints else None
    except (OSError, ValueError, UnicodeError, KeyError):
        ordered = None
        reachable_direction = None
    possible = [d for d in (explicit_direction, label_direction, ordered, reachable_direction) if d is not None]
    if any(d != possible[0] for d in possible):
        return {**base, "status": "unmatched", "reason": "conflicting_direction"}
    direction = possible[0] if possible else None
    if not isinstance(direction, str) or direction not in DIRECTIONS:
        if explicit_direction is None and label_direction is None:
            base.update(_station_context(line, board, alight))
        if line == "5호선":
            try:
                base["direction_detail"] = _line5_sequence_issue(names, _direction_pairs())
            except (OSError, KeyError, ValueError, UnicodeError, csv.Error):
                base["direction_detail"] = "direction_reference_unavailable"
        elif len(set(names)) != len(names):
            base["direction_detail"] = "repeated_stop"
        elif line in {"2호선", "6호선"}:
            base["direction_detail"] = "circular_or_branch_unverified"
        else:
            base["direction_detail"] = "unverified_adjacency_or_branch"
        return {**base, "status": "unmatched", "reason": "missing_verified_direction"}
    base.update(direction=direction, board_station=board, alight_station=alight,
                direction_basis="explicit" if explicit_direction or label_direction else
                "official_unique_reachability_20250930" if reachable_direction else "official_station_order_20250930",
                direction_detail="verified_skipped_stops" if reachable_direction else "verified_adjacent_or_explicit")
    day = leg.get("service_day_kind")
    if leg.get("holiday_status") == "unknown":
        return {**base, "status": "unmatched", "reason": "holiday_day_kind_unknown"}
    days = ("평일", "토요일", "일요일")
    if day is not None and day not in days:
        return {**base, "status": "unmatched", "reason": "invalid_service_day"}
    basis = "day_profile"
    columns = []
    if leg.get("boarding_at") is not None:
        start = end = _moment(leg["boarding_at"])
        basis = "boarding_at"
    elif any(leg.get(k) is not None for k in ("boarding_window_start", "boarding_window_end")):
        start, end = (_moment(leg.get(k)) for k in ("boarding_window_start", "boarding_window_end"))
        basis = "bounded_boarding_window"
    if basis != "day_profile":
        if start is None or end is None or start > end:
            return {**base, "status": "unmatched", "reason": "invalid_boarding_time_range"}
        service_day = start - timedelta(hours=1)
        if service_day.date() != (end - timedelta(hours=1)).date() or not _time_column(start) or not _time_column(end):
            return {**base, "status": "unmatched", "reason": "outside_published_time_slots"}
        if day is None:
            day = _day_kind(service_day)
        cursor = start.replace(minute=start.minute // 30 * 30, second=0, microsecond=0)
        while cursor <= end:
            columns.append(_time_column(cursor))
            cursor += timedelta(minutes=30)
    try:
        rows = _rows()
    except (OSError, ValueError, UnicodeError):
        return {**base, "status": "unavailable", "reason": "source_file_unavailable"}
    profiles = []
    reason = "station_or_direction_not_in_source"
    for day_kind in (day,) if day else days:
        board_rows = rows.get((day_kind, line, board, direction), [])
        alight_rows = rows.get((day_kind, line, alight, direction), [])
        if not board_rows or not alight_rows:
            continue
        if len(board_rows) != 1 or len(alight_rows) != 1:
            return {**base, "status": "unmatched", "reason": "ambiguous_station_name"}
        row = board_rows[0]
        series = _slots(row, columns or list(row)[5:])
        if not any(slot["value_pct"] is not None for slot in series):
            reason = "source_value_missing"
            continue
        profiles.append({"day_kind": day_kind, "slots": series})
    if not profiles:
        return {**base, "status": "unmatched", "reason": reason}
    if day is None:
        return {**base, "status": "partial", "reason": "service_day_unspecified",
                "time_basis": "day_profiles", "profiles": profiles}
    series = profiles[0]["slots"]
    return {**base, "status": "partial", "reason": "boarding_station_only", "day_kind": day,
            "time_basis": basis, "slots": series,
            **(series[0] if len(series) == 1 else {})}


def route_reference(candidate: Mapping[str, Any]) -> dict[str, Any]:
    legs = [evaluate_leg(leg, index) for index, leg in enumerate(candidate.get("legs") or [])
            if isinstance(leg, Mapping) and leg.get("mode") == "subway"]
    return {"source": SOURCE, "status": "not_applicable" if not legs else
            "partial" if any(leg["status"] == "partial" for leg in legs) else "unobserved",
            "kind": "historical_30min_station_average", "included_in_score": False,
            "whole_route_observed": False, "legs": legs, "external_api_calls": 0}


def selected_reference(selected, candidates):
    """First subway boarding only. Never substitute a later transfer or infer a time."""
    result = route_reference(selected)
    rows, frames, automatic = [], {}, []
    durations = [c.get("duration_min") for c in candidates if type(c.get("duration_min")) is int
                 and c["duration_min"] > 0 and c.get("service_running") is not False]
    for number, candidate in enumerate(candidates, 1):
        cid = candidate["candidate_id"]
        minutes = candidate.get("duration_min")
        row = dict(candidate_id=cid, number=number, minutes=minutes,
                   transfers=candidate.get("transfers"), extra_min=minutes - min(durations)
                   if durations and type(minutes) is int and minutes > 0 else None)
        rows.append(row)
        if candidate.get("service_running") is False:
            row["reason"] = "운행 종료"
            continue
        first = next(((i, leg) for i, leg in enumerate(candidate.get("legs") or [])
                      if isinstance(leg, Mapping) and leg.get("mode") == "subway"), None)
        if first is None:
            row["reason"] = "지하철 없음"
            continue
        index, leg = first
        item = evaluate_leg(leg, index)
        if item["status"] != "partial" or not item.get("direction"):
            row["reason"] = "승차 방향 미확정" if item.get("reason") == "missing_verified_direction" else "역·노선 또는 통계 미확인"
            continue
        row.update(line=leg["line"], board=item["board_station"], alight=item["alight_station"],
                   direction=item["direction"])
        timed = item["time_basis"] in ("boarding_at", "bounded_boarding_window")
        row["time_basis"] = item["time_basis"]
        profiles = item.get("profiles") or [item]
        keys = []
        for profile in profiles:
            for slot in profile["slots"]:
                key = profile["day_kind"] + " " + slot["time_slot"]
                keys.append(key)
                value = slot["value_pct"]
                if value is not None:
                    frames.setdefault(key, {})[cid] = value
        automatic.append(keys[0] if timed and len(keys) == 1 else None)
    options = []
    for label, values in frames.items():
        if len(values) < 2:
            continue
        low = min(values.values())
        options.append(dict(label=label, values=values, lowest=[
            cid for cid, value in values.items() if value == low and low < max(values.values())]))
    common = automatic[0] if automatic and len(set(automatic)) == 1 else None
    result["comparison"] = dict(rows=rows, options=options,
        automatic=next((o["label"] for o in options if o["label"] == common and
                        len(o["values"]) == len(automatic)), None))
    return result
