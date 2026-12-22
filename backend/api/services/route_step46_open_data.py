"""STEP 46 open-data parsers, validators, and Line 9 conditional onboard evaluator.

Handles the 15 datasets staged in ``output/open_data/step45`` without external
third-party dependencies (stdlib ``zipfile`` + ``xml.etree.ElementTree`` + ``csv``):
1. Seoul Metro Line 9 (2026 priority): distinguishes local vs express and
   upbound (상선, 개화->중앙보훈병원) vs downbound (하선, 중앙보훈병원->개화).
   Kept separate from Seoul Metro 1~8 (2026 Q3) because operator, survey period,
   and holiday grouping differ.
2. S-DoT people-flow CSVs: explicitly validates and repairs the 9-header vs
   8-data shifted column mismatch, tracks missing dates/hours, and joins sensor
   codes to official sensor locations as ``reference_only`` / same-sensor time
   alternatives (never promoted to CityData P/S walk observation coverage).
3. Seoul living population ORGN_CT ZIPs: explicitly distinguished from true
   250m grid data (``is_250m_grid=False``) because rows are keyed by 8-digit
   administrative dong (``행정동코드``) and origin residence code
   (``대도시권거주지코드``), with trailing load-date column and ``*`` masking.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from math import cos, isfinite, radians, sqrt
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

KST = timezone(timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STEP45_DIR = REPO_ROOT / "output" / "open_data" / "step45"
DEFAULT_SDOT_LOCATIONS = REPO_ROOT / "output" / "sdot_source" / "seoul_sdot_sensor_locations_2025-11-13.xlsx"

XLSX_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}

LINE9_SOURCE = "seoul_line9_2026_historical"
LINE9_PRIORITY_FILENAME = "2026년 9호선(종합) 역별 시간별 혼잡도 자료.xlsx"
LINE9_DIRECTIONS = ("상선", "하선")
LINE9_TRAIN_TYPES = ("일반", "급행")
LINE9_DAY_KINDS = ("평일", "휴일")

SDOT_EXPECTED_HEADER = [
    "모델명", "시리얼", "센서시간", "지역구분", "자치구역",
    "행정구역", "유동인구수", "데이터수집시간", "데이터구분번호",
]
SDOT_ACTUAL_DATA_COLUMNS = [
    "유동인구수", "모델명", "시리얼", "센서시간", "지역구분",
    "자치구역", "행정구역", "데이터수집시간",
]

ORGN_CT_REQUIRED_HEADERS = {
    "일자", "시각", "행정동코드", "순위", "대도시권거주지코드", "생활인구합계",
}

_LINE9_LABEL_RE = re.compile(
    r"^(?:수도권\s*|서울\s*)?9호선"
    r"(?:\s*(?:\(([^)]+)\)|\s*(일반|급행|상선|하선)))*"
    r"\s*$"
)


def resolve_step45_dir(data_dir: str | Path | None = None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    env = os.environ.get("ROUTE_STEP45_DATA_DIR")
    if env:
        return Path(env)
    if DEFAULT_STEP45_DIR.is_dir():
        return DEFAULT_STEP45_DIR
    sibling = REPO_ROOT.parent / "noldaga-data" / "open_data" / "step45"
    return sibling if sibling.is_dir() else DEFAULT_STEP45_DIR


def resolve_sdot_locations_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get("ROUTE_SDOT_LOCATIONS_FILE")
    if env:
        return Path(env)
    if DEFAULT_SDOT_LOCATIONS.is_file():
        return DEFAULT_SDOT_LOCATIONS
    sibling = REPO_ROOT.parent / "noldaga-data" / "sdot_source" / DEFAULT_SDOT_LOCATIONS.name
    return sibling if sibling.is_file() else DEFAULT_SDOT_LOCATIONS


def _parse_xlsx_sheets(path: Path) -> dict[str, list[dict[str, str]]]:
    """Read all worksheets of an XLSX file using only stdlib zipfile + XML."""
    with zipfile.ZipFile(path) as archive:
        wb = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_map = {el.attrib["Id"]: el.attrib["Target"] for el in rels}
        strings: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            ss = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            strings = ["".join(si.itertext()) for si in ss.findall("m:si", XLSX_NS)]
        result: dict[str, list[dict[str, str]]] = {}
        rel_attr = f"{{{XLSX_NS['r']}}}id"
        for sheet in wb.findall(".//m:sheet", XLSX_NS):
            name = sheet.attrib["name"]
            target = rel_map[sheet.attrib[rel_attr]].lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target
            root = ElementTree.fromstring(archive.read(target))
            rows: list[dict[str, str]] = []
            for row in root.findall(".//m:row", XLSX_NS):
                cells: dict[str, str] = {}
                for cell in row.findall("m:c", XLSX_NS):
                    col = cell.attrib.get("r", "").rstrip("0123456789")
                    ctype = cell.attrib.get("t")
                    val = cell.find("m:v", XLSX_NS)
                    if ctype == "inlineStr":
                        text = "".join(cell.itertext())
                    elif val is not None:
                        raw = val.text or ""
                        text = strings[int(raw)] if ctype == "s" else raw
                    else:
                        text = ""
                    if col and text != "":
                        cells[col] = text
                if cells:
                    rows.append(cells)
            result[name] = rows
    return result


# ---------------------------------------------------------------------------
# 1. Line 9 (2026 priority) — local/express & upbound/downbound onboard data
# ---------------------------------------------------------------------------


def _parse_line9_label(label: Any) -> tuple[bool, str | None, str | None]:
    """Return (is_line9, explicit_train_type, explicit_direction)."""
    if not isinstance(label, str):
        return False, None, None
    cleaned = label.strip()
    if "9호선" not in cleaned:
        return False, None, None
    # Strip optional prefix and inspect tokens carefully; reject unknown lines like "19호선".
    stripped = re.sub(r"^(?:수도권|서울)\s*", "", cleaned)
    if not stripped.startswith("9호선"):
        return False, None, None
    rest = stripped[len("9호선"):].strip()
    train_types: set[str] = set()
    directions: set[str] = set()
    if rest:
        tokens = [t.strip() for t in re.findall(r"[가-힣a-zA-Z0-9]+", rest) if t.strip()]
        for tok in tokens:
            low = tok.lower()
            if tok == "일반" or low == "local":
                train_types.add("일반")
            elif tok == "급행" or low == "express":
                train_types.add("급행")
            elif tok in ("상선", "하선"):
                directions.add(tok)
            else:
                return False, None, None
    if len(train_types) > 1 or len(directions) > 1:
        return False, None, None
    return (
        True,
        next(iter(train_types)) if train_types else None,
        next(iter(directions)) if directions else None,
    )


def is_line9_label(label: Any) -> bool:
    ok, _, _ = _parse_line9_label(label)
    return ok


def _normalize_train_type(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    low = raw.strip().lower()
    if low in ("일반", "local", "all_stop"):
        return "일반"
    if low in ("급행", "express"):
        return "급행"
    return None


@lru_cache(maxsize=4)
def load_line9_2026(xlsx_path: str) -> dict[str, Any]:
    """Load and validate the priority 2026 Line 9 comprehensive congestion workbook."""
    path = Path(xlsx_path)
    sheets = _parse_xlsx_sheets(path)
    expected_sheets = [
        f"{direction}{train_type}({day_kind})"
        for direction in LINE9_DIRECTIONS
        for train_type in LINE9_TRAIN_TYPES
        for day_kind in LINE9_DAY_KINDS
    ]
    missing = [name for name in expected_sheets if name not in sheets]
    if missing:
        raise ValueError(f"missing_line9_sheets:{','.join(missing)}")

    tables: dict[tuple[str, str, str], dict[str, dict[str, float | None]]] = {}
    slot_orders: dict[tuple[str, str, str], list[str]] = {}
    station_orders: dict[str, list[str]] = {}
    basis_notes: dict[str, str] = {}

    for direction in LINE9_DIRECTIONS:
        for train_type in LINE9_TRAIN_TYPES:
            for day_kind in LINE9_DAY_KINDS:
                sheet_name = f"{direction}{train_type}({day_kind})"
                rows = sheets[sheet_name]
                if len(rows) < 4:
                    raise ValueError(f"invalid_line9_sheet_rows:{sheet_name}")
                basis_notes[sheet_name] = next(iter(rows[0].values()), "").strip()
                header = rows[1]
                if header.get("A", "").strip() != "구분":
                    raise ValueError(f"invalid_line9_header:{sheet_name}")
                slot_cols = [(col, label.strip()) for col, label in header.items() if col != "A"]
                slot_labels = [label for _, label in slot_cols]
                stations: list[str] = []
                station_map: dict[str, dict[str, float | None]] = {}
                for row in rows[2:]:
                    station = row.get("A", "").strip()
                    if not station:
                        continue
                    stations.append(station)
                    values: dict[str, float | None] = {}
                    for col, slot_label in slot_cols:
                        raw = row.get(col)
                        try:
                            num = float(raw) if raw is not None else 0.0
                        except ValueError:
                            num = 0.0
                        values[slot_label] = round(num, 2) if 0.0 < num < float("inf") else None
                    station_map[station] = values
                tables[(direction, train_type, day_kind)] = station_map
                slot_orders[(direction, train_type, day_kind)] = slot_labels
                if train_type not in station_orders:
                    station_orders[train_type] = stations
                elif station_orders[train_type] != stations:
                    raise ValueError(f"inconsistent_line9_station_order:{sheet_name}")

    # Verify terminal zero invariant that proves 상선 = 개화->중앙보훈병원, 하선 = 중앙보훈병원->개화.
    local_order = station_orders["일반"]
    express_order = station_orders["급행"]
    if (any(v is not None for v in tables[("상선", "일반", "평일")][local_order[-1]].values())
            or any(v is not None for v in tables[("하선", "일반", "평일")][local_order[0]].values())):
        raise ValueError("line9_terminal_direction_invariant_failed")

    return {
        "source": LINE9_SOURCE,
        "file": str(path),
        "basis_period": "2026.07.06~2026.07.31",
        "basis_notes": basis_notes,
        "local_order": local_order,
        "local_index": {name: i for i, name in enumerate(local_order)},
        "express_order": express_order,
        "express_index": {name: i for i, name in enumerate(express_order)},
        "express_stations": set(express_order),
        "slot_orders": slot_orders,
        "tables": tables,
    }


def _line9_time_slot(moment: datetime) -> str | None:
    minutes = moment.hour * 60 + moment.minute
    if minutes < 60:
        minutes += 24 * 60
    if not 330 <= minutes < 1500:
        return None
    start = 330 + ((minutes - 330) // 30) * 30
    end = start + 29
    sh, sm = divmod(start, 60)
    eh, em = divmod(end, 60)
    return f"{sh % 24:02d}:{sm:02d}~{eh % 24:02d}:{em:02d}"


def _parse_moment_kst(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw)
        return dt.astimezone(KST) if dt.tzinfo else None
    except ValueError:
        return None


def _line9_day_kind(moment: datetime) -> tuple[str, bool]:
    if moment.weekday() >= 5:
        return "휴일", True
    return "평일", False


def _normalize_line9_station(name: Any, known: set[str]) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    cleaned = name.strip()
    if cleaned in known:
        return cleaned
    if "(" in cleaned and cleaned.endswith(")"):
        base = cleaned.partition("(")[0].strip()
        if base in known:
            return base
    return None


def _resolve_line9_direction_and_type(
    leg: Mapping[str, Any],
    data: Mapping[str, Any],
    *,
    label_train_type: str | None,
    label_direction: str | None,
) -> dict[str, Any]:
    stops = leg.get("stops")
    if not isinstance(stops, list) or len(stops) < 2:
        return {"ok": False, "reason": "missing_board_or_alight_station"}

    local_index: dict[str, int] = data["local_index"]
    express_index: dict[str, int] = data["express_index"]
    known = set(local_index)

    names = [_normalize_line9_station(s.get("name") if isinstance(s, Mapping) else None, known) for s in stops]
    if any(n is None for n in names):
        return {"ok": False, "reason": "unmatched_line9_station"}
    if len(set(names)) != len(names):
        return {"ok": False, "reason": "repeated_station_in_leg"}

    indices = [local_index[n] for n in names]  # type: ignore[index]
    increasing = all(a < b for a, b in zip(indices, indices[1:]))
    decreasing = all(a > b for a, b in zip(indices, indices[1:]))
    if not (increasing or decreasing):
        return {"ok": False, "reason": "inconsistent_line9_stop_order"}
    ordered_direction = "상선" if increasing else "하선"

    explicit_direction = leg.get("onboard_direction")
    if explicit_direction is not None and explicit_direction not in LINE9_DIRECTIONS:
        return {"ok": False, "reason": "invalid_direction"}
    possible_dirs = [d for d in (explicit_direction, label_direction, ordered_direction) if d is not None]
    if any(d != possible_dirs[0] for d in possible_dirs):
        return {"ok": False, "reason": "conflicting_direction"}
    direction = possible_dirs[0]
    direction_basis = (
        "explicit" if (explicit_direction or label_direction) else "official_line9_station_order_2026"
    )

    explicit_raw = leg.get("train_type") if leg.get("train_type") is not None else leg.get("service_type")
    explicit_type = _normalize_train_type(explicit_raw)
    if explicit_raw is not None and explicit_type is None:
        return {"ok": False, "reason": "invalid_train_type"}
    if explicit_type and label_train_type and explicit_type != label_train_type:
        return {"ok": False, "reason": "conflicting_train_type"}
    declared_type = explicit_type or label_train_type

    all_express = all(n in express_index for n in names)
    if not all_express:
        if declared_type == "급행":
            return {"ok": False, "reason": "conflicting_train_type_non_express_stop"}
        train_type = "일반"
        train_type_basis = "explicit" if declared_type == "일반" else "non_express_stop_present"
    elif declared_type is not None:
        train_type = declared_type
        train_type_basis = "explicit"
    else:
        # All stops are express stations and no explicit label was provided.
        # Only infer express if consecutive stops are exact adjacent express stops
        # that skip at least one non-express local station between them.
        exp_indices = [express_index[n] for n in names]  # type: ignore[index]
        step = 1 if direction == "상선" else -1
        adjacent_express = all(b - a == step for a, b in zip(exp_indices, exp_indices[1:]))
        skips_local = any(abs(b - a) > 1 for a, b in zip(indices, indices[1:]))
        if adjacent_express and skips_local:
            train_type = "급행"
            train_type_basis = "skipped_local_stops"
        else:
            return {
                "ok": False,
                "reason": "line9_train_type_ambiguous",
                "direction": direction,
                "direction_basis": direction_basis,
                "board_station": names[0],
                "alight_station": names[-1],
                "ambiguous_train_types": ["일반", "급행"],
            }

    return {
        "ok": True,
        "direction": direction,
        "direction_basis": direction_basis,
        "train_type": train_type,
        "train_type_basis": train_type_basis,
        "board_station": names[0],
        "alight_station": names[-1],
    }


def evaluate_line9_leg(
    leg: Mapping[str, Any],
    index: int,
    *,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a Line 9 subway leg using the priority 2026 workbook.

    Fails closed when train type (일반/급행) or direction (상선/하선) is
    ambiguous or conflicting, and never mixes 9호선 with 1~8호선 Q3 stats.
    """
    base: dict[str, Any] = {
        "leg_index": index,
        "source": LINE9_SOURCE,
        "kind": "historical_30min_station_average",
        "line": "9호선",
        "included_in_score": False,
        "whole_leg_observed": False,
        "value_pct": None,
    }
    ok, label_train_type, label_direction = _parse_line9_label(leg.get("line"))
    if not ok:
        return {**base, "status": "unsupported", "reason": "not_line9"}

    xlsx_path = resolve_step45_dir(data_dir) / LINE9_PRIORITY_FILENAME
    if not xlsx_path.is_file():
        return {**base, "status": "unavailable", "reason": "line9_2026_file_not_installed"}

    try:
        data = load_line9_2026(str(xlsx_path))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return {**base, "status": "unavailable", "reason": "line9_2026_file_invalid"}

    base["basis_period"] = data["basis_period"]
    resolved = _resolve_line9_direction_and_type(
        leg, data, label_train_type=label_train_type, label_direction=label_direction
    )
    if not resolved["ok"]:
        extra = {k: v for k, v in resolved.items() if k != "ok"}
        return {**base, "status": "unmatched", **extra}

    direction = resolved["direction"]
    train_type = resolved["train_type"]
    board = resolved["board_station"]
    alight = resolved["alight_station"]
    base.update(
        direction=direction,
        direction_basis=resolved["direction_basis"],
        train_type=train_type,
        train_type_basis=resolved["train_type_basis"],
        board_station=board,
        alight_station=alight,
    )

    if leg.get("holiday_status") == "unknown":
        return {**base, "status": "unmatched", "reason": "holiday_day_kind_unknown"}

    raw_day = leg.get("service_day_kind")
    day: str | None = None
    holiday_merged = False
    if raw_day is not None:
        if raw_day == "평일":
            day = "평일"
        elif raw_day in ("휴일", "토요일", "일요일"):
            day = "휴일"
            holiday_merged = True
        else:
            return {**base, "status": "unmatched", "reason": "invalid_service_day"}

    basis = "day_profile"
    columns: list[str] = []
    start = end = None
    if leg.get("boarding_at") is not None:
        start = end = _parse_moment_kst(leg["boarding_at"])
        basis = "boarding_at"
    elif any(leg.get(k) is not None for k in ("boarding_window_start", "boarding_window_end")):
        start = _parse_moment_kst(leg.get("boarding_window_start"))
        end = _parse_moment_kst(leg.get("boarding_window_end"))
        basis = "bounded_boarding_window"

    if basis != "day_profile":
        if start is None or end is None or start > end:
            return {**base, "status": "unmatched", "reason": "invalid_boarding_time_range"}
        service_day = start - timedelta(hours=1)
        if service_day.date() != (end - timedelta(hours=1)).date():
            return {**base, "status": "unmatched", "reason": "outside_published_time_slots"}
        if not _line9_time_slot(start) or not _line9_time_slot(end):
            return {**base, "status": "unmatched", "reason": "outside_published_time_slots"}
        if day is None:
            day, holiday_merged = _line9_day_kind(service_day)
        cursor = start.replace(minute=(start.minute // 30) * 30, second=0, microsecond=0)
        while cursor <= end:
            slot = _line9_time_slot(cursor)
            if slot is None:
                return {**base, "status": "unmatched", "reason": "outside_published_time_slots"}
            columns.append(slot)
            cursor += timedelta(minutes=30)

    profiles = []
    reason = "station_or_direction_not_in_source"
    for day_kind in (day,) if day else LINE9_DAY_KINDS:
        table = data["tables"].get((direction, train_type, day_kind), {})
        station_slots = table.get(board)
        if not station_slots:
            continue
        published_slots = data["slot_orders"][(direction, train_type, day_kind)]
        if columns and any(col not in station_slots for col in columns):
            reason = "outside_published_time_slots"
            continue
        selected_cols = columns or published_slots
        series = [{"time_slot": col, "value_pct": station_slots.get(col)} for col in selected_cols]
        if not any(s["value_pct"] is not None for s in series):
            reason = "source_value_missing"
            continue
        profiles.append({"day_kind": day_kind, "slots": series})

    if not profiles:
        return {**base, "status": "unmatched", "reason": reason}

    if day is None:
        return {
            **base,
            "status": "partial",
            "reason": "service_day_unspecified",
            "time_basis": "day_profiles",
            "holiday_merged": True,
            "profiles": profiles,
        }

    series = profiles[0]["slots"]
    return {
        **base,
        "status": "partial",
        "reason": "boarding_station_only",
        "day_kind": day,
        "holiday_merged": holiday_merged or day == "휴일",
        "time_basis": basis,
        "slots": series,
        **(series[0] if len(series) == 1 else {}),
    }


def evaluate_any_subway_leg(
    leg: Mapping[str, Any],
    index: int,
    *,
    step45_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Dispatch 1~8호선 to Seoul Metro Q3 and 9호선 to Line 9 2026 evaluator."""
    if is_line9_label(leg.get("line")):
        return evaluate_line9_leg(leg, index, data_dir=step45_dir)
    from api.services.subway_onboard_reference import evaluate_leg
    return evaluate_leg(leg, index)


# ---------------------------------------------------------------------------
# 2. S-DoT People Flow — schema mismatch validator, outage detector, reference
# ---------------------------------------------------------------------------


@lru_cache(maxsize=2)
def load_sdot_locations(xlsx_path: str) -> dict[str, dict[str, Any]]:
    """Load official S-DoT sensor locations keyed by Column B (방문자 센서코드)."""
    sheets = _parse_xlsx_sheets(Path(xlsx_path))
    first_sheet = next(iter(sheets.values()), [])
    locations: dict[str, dict[str, Any]] = {}
    for row in first_sheet[1:]:
        code = row.get("B", "").strip()
        if not code:
            continue
        try:
            lat, lng = float(row["E"]), float(row["F"])
        except (KeyError, ValueError):
            continue
        if not (37.0 <= lat <= 38.0 and 126.0 <= lng <= 128.0):
            continue
        locations[code] = {
            "sensor_code": code,
            "serial": row.get("C", "").strip(),
            "address": row.get("D", "").strip(),
            "latitude": lat,
            "longitude": lng,
        }
    return locations


def parse_sdot_csv(path: str | Path) -> dict[str, Any]:
    """Parse and validate a single S-DoT people-flow CSV, exposing header/data mismatch."""
    return _parse_sdot_csv(path)


def _parse_sdot_csv(path, *, activity=None, aggregate=None) -> dict[str, Any]:
    file_path = Path(path)

    @lru_cache(maxsize=4096)
    def parse_timestamp(value: str) -> datetime:
        return datetime.strptime(value, "%Y-%m-%d_%H:%M:%S")
    with file_path.open("r", encoding="cp949", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, None)
        if not header:
            raise ValueError("empty_sdot_csv")
        header_mismatch = (header == SDOT_EXPECTED_HEADER)
        col_counts: Counter[int] = Counter()
        dates: Counter[str] = Counter()
        hours: set[str] = set()
        records: list[dict[str, Any]] = []
        rejected = 0
        min_ts: str | None = None
        max_ts: str | None = None

        for row in reader:
            # Preserve the reliability catalog's raw eight-field activity rule,
            # independently of validation of visitor counts and timestamps.
            if activity is not None and len(row) == 8:
                sensor_hours, sensor_region = activity
                code = row[2].strip().lstrip("0") or "0"
                sensor_hours[code].add(row[3].strip()[:13])
                sensor_region[code] = row[4].strip()
            if not any(cell.strip() for cell in row):
                continue
            col_counts[len(row)] += 1
            if len(row) == 8 and header_mismatch:
                count_raw, model, serial, sensor_time, region, gu, dong, collected = [c.strip() for c in row]
            elif len(row) == len(header) and "유동인구수" in header and "시리얼" in header:
                mapped = dict(zip(header, [c.strip() for c in row]))
                count_raw = mapped.get("유동인구수", "")
                model = mapped.get("모델명", "")
                serial = mapped.get("시리얼", "")
                sensor_time = mapped.get("센서시간", "")
                region = mapped.get("지역구분", "")
                gu = mapped.get("자치구역", "")
                dong = mapped.get("행정구역", "")
                collected = mapped.get("데이터수집시간", "")
            else:
                rejected += 1
                continue
            try:
                count = int(count_raw)
                if count < 0 or not model.startswith("SDOT") or not serial.isdigit():
                    rejected += 1
                    continue
                parsed_ts = parse_timestamp(sensor_time)
            except ValueError:
                rejected += 1
                continue
            date_key = sensor_time[:10]
            hour_key = sensor_time[:13]
            dates[date_key] += 1
            hours.add(hour_key)
            if min_ts is None or sensor_time < min_ts:
                min_ts = sensor_time
            if max_ts is None or sensor_time > max_ts:
                max_ts = sensor_time
            code = serial.lstrip("0") or "0"
            if aggregate is not None:
                aggregate(code, count, parsed_ts, date_key)
                continue
            records.append({
                "visitor_count": count,
                "model": model,
                "serial": serial,
                "sensor_code": code,
                "sensor_time": sensor_time,
                "dt": parsed_ts,
                "region_type": region,
                "gu": gu,
                "dong": dong,
                "collected_at": collected,
            })

    return {
        "file": file_path.name,
        "header_column_count": len(header),
        "header": header,
        "data_column_counts": dict(col_counts),
        "header_data_mismatch": len(header) != 8 and set(col_counts) == {8},
        "actual_column_order": SDOT_ACTUAL_DATA_COLUMNS if (len(header) != 8 and set(col_counts) == {8}) else header,
        "valid_rows": dates.total(),
        "rejected_rows": rejected,
        "dates": dict(sorted(dates.items())),
        "hours": hours,
        "sensor_time_min": min_ts,
        "sensor_time_max": max_ts,
        "records": records,
    }


_SDOT_BUNDLE_LOCK = Lock()


def _load_sdot_bundle_cached(data_dir_str: str, locations_str: str) -> dict[str, Any]:
    # Lock outside the cache so waiting callers see the completed entry.
    with _SDOT_BUNDLE_LOCK:
        return _build_sdot_bundle(data_dir_str, locations_str)


@lru_cache(maxsize=2)
def _build_sdot_bundle(data_dir_str: str, locations_str: str) -> dict[str, Any]:
    data_dir = Path(data_dir_str)
    csv_files = sorted(data_dir.glob("S_DOT_PEOPLE_*.csv"))
    if not csv_files:
        raise FileNotFoundError("no_sdot_csv_files")

    locations = load_sdot_locations(locations_str) if Path(locations_str).is_file() else {}
    file_audits = []
    all_hours: set[str] = set()
    all_dates: Counter[str] = Counter()
    all_serials: set[str] = set()
    # Aggregate by (sensor_code, day_kind, hour) -> {sum, count, days: set[str]}
    agg_sum: dict[tuple[str, str, int], int] = defaultdict(int)
    agg_cnt: dict[tuple[str, str, int], int] = defaultdict(int)
    agg_days: dict[tuple[str, str, int], set[str]] = defaultdict(set)

    sensor_hours: dict[str, set[str]] = defaultdict(set)
    sensor_region: dict[str, str] = {}
    def aggregate(code, count, dt, date_key):
        all_serials.add(code)
        day_kind = "weekend" if dt.weekday() >= 5 else "weekday"
        key = (code, day_kind, dt.hour)
        agg_sum[key] += count
        agg_cnt[key] += 1
        agg_days[key].add(date_key)

    for csv_path in csv_files:
        parsed = _parse_sdot_csv(csv_path, activity=(sensor_hours, sensor_region), aggregate=aggregate)
        all_hours.update(parsed["hours"])
        all_dates.update(parsed["dates"])
        file_audits.append({k: v for k, v in parsed.items() if k not in ("records", "hours")})

    # Detect expected window from filenames (YYYY.MM.DD-MM.DD) or min/max dates.
    date_bounds = []
    for p in csv_files:
        m = re.search(r"(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})", p.name)
        if m:
            y, m1, d1, m2, d2 = map(int, m.groups())
            start_d = datetime(y, m1, d1)
            end_y = y + 1 if m2 < m1 else y
            end_d = datetime(end_y, m2, d2)
            date_bounds.append((start_d, end_d))
    missing_full_dates: list[str] = []
    partial_dates: dict[str, int] = {}
    missing_hours: list[str] = []
    if date_bounds:
        span_start = min(a for a, _ in date_bounds)
        span_end = max(b for _, b in date_bounds)
        day_cur = span_start
        while day_cur <= span_end:
            dstr = day_cur.strftime("%Y-%m-%d")
            cnt = all_dates.get(dstr, 0)
            if cnt == 0:
                missing_full_dates.append(dstr)
            elif cnt < 10000:
                partial_dates[dstr] = cnt
            day_cur += timedelta(days=1)
        hr_cur = span_start
        hr_end = span_end + timedelta(hours=23)
        while hr_cur <= hr_end:
            hstr = hr_cur.strftime("%Y-%m-%d_%H")
            if hstr not in all_hours:
                missing_hours.append(hstr)
            hr_cur += timedelta(hours=1)

    matched_codes = sorted(c for c in all_serials if c in locations)
    unmatched_codes = sorted(c for c in all_serials if c not in locations)
    hourly_stats = {
        key: {
            "mean_visitor_count": round(agg_sum[key] / agg_cnt[key], 2),
            "observations": agg_cnt[key],
            "observed_days": len(agg_days[key]),
        }
        for key in agg_sum
    }

    return {
        "source": "seoul_sdot_people_oa22832",
        "reference_only": True,
        "walk_coverage_upgraded": False,
        "files": file_audits,
        "total_valid_rows": sum(f["valid_rows"] for f in file_audits),
        "total_rejected_rows": sum(f["rejected_rows"] for f in file_audits),
        "any_header_data_mismatch": any(f["header_data_mismatch"] for f in file_audits),
        "unique_sensors": len(all_serials),
        "matched_location_sensors": len(matched_codes),
        "unmatched_location_sensors": unmatched_codes,
        "missing_full_dates": missing_full_dates,
        "partial_dates": partial_dates,
        "missing_hours_count": len(missing_hours),
        "missing_hour_range": [missing_hours[0], missing_hours[-1]] if missing_hours else [],
        "hourly_stats": hourly_stats,
        "locations": locations,
        "_sensor_activity": {
            code: (len(hours), sensor_region[code]) for code, hours in sensor_hours.items()
        },
    }


def audit_sdot_bundle(
    data_dir: str | Path | None = None,
    locations_path: str | Path | None = None,
) -> dict[str, Any]:
    bundle = _load_sdot_bundle_cached(
        str(resolve_step45_dir(data_dir)),
        str(resolve_sdot_locations_path(locations_path)),
    )
    return {k: v for k, v in bundle.items() if k not in ("hourly_stats", "locations", "_sensor_activity")}


def sdot_sensor_time_profile(
    *,
    sensor_code: str,
    day_kind: str,
    hour: int,
    data_dir: str | Path | None = None,
    locations_path: str | Path | None = None,
    min_observed_days: int = 3,
) -> dict[str, Any]:
    """Historical S-DoT point profile for one sensor; never a walk-route crowd score."""
    if day_kind not in ("weekday", "weekend") or not (0 <= hour <= 23):
        return {"status": "invalid_selection", "reference_only": True}
    bundle = _load_sdot_bundle_cached(
        str(resolve_step45_dir(data_dir)),
        str(resolve_sdot_locations_path(locations_path)),
    )
    norm_code = str(sensor_code).strip().lstrip("0") or "0"
    entry = bundle["hourly_stats"].get((norm_code, day_kind, hour))
    if entry is None:
        return {"status": "unobserved", "sensor_code": norm_code, "reference_only": True}
    all_hours = {
        h: row["mean_visitor_count"]
        for (c, dk, h), row in bundle["hourly_stats"].items()
        if c == norm_code and dk == day_kind
    }
    peak = max(all_hours.values()) if all_hours else 0.0
    sufficient = entry["observed_days"] >= min_observed_days
    return {
        "status": "historical_sensor_reference" if sufficient else "insufficient_observed_days",
        "source": bundle["source"],
        "sensor_code": norm_code,
        "day_kind": day_kind,
        "hour": hour,
        "mean_visitor_count": entry["mean_visitor_count"],
        "observations": entry["observations"],
        "observed_days": entry["observed_days"],
        "relative_to_sensor_peak": round(entry["mean_visitor_count"] / peak, 4) if peak > 0 else None,
        "missing_period_detected": bool(bundle["missing_full_dates"]),
        "missing_hours_count": bundle["missing_hours_count"],
        "location": bundle["locations"].get(norm_code),
        "reference_only": True,
        "walk_coverage_upgraded": False,
    }


def sdot_same_sensor_time_choice(choices: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Compare historical S-DoT counts across hours ONLY for the exact same sensor."""
    valid = {
        cid: row for cid, row in choices.items()
        if row.get("status") == "historical_sensor_reference"
        and isinstance(row.get("mean_visitor_count"), (int, float))
        and isfinite(row["mean_visitor_count"])
    }
    if len(valid) < 2:
        return {"candidate_id": None, "reason": "fewer_than_two_valid_sensor_choices",
                "scope": "same_sensor_historical_time_alternative", "reference_only": True,
                "whole_route_crowding": False}
    bases = {(row.get("source"), row.get("sensor_code"), row.get("day_kind")) for row in valid.values()}
    if len(bases) != 1:
        return {"candidate_id": None, "reason": "different_sensor_or_day_kind",
                "scope": "same_sensor_historical_time_alternative", "reference_only": True,
                "whole_route_crowding": False}
    best = min(row["mean_visitor_count"] for row in valid.values())
    winners = [cid for cid, row in valid.items() if row["mean_visitor_count"] == best]
    return {
        "candidate_id": winners[0] if len(winners) == 1 else None,
        "reason": "historical_sensor_time_preference" if len(winners) == 1 else "tie",
        "scope": "same_sensor_historical_time_alternative",
        "values": {cid: row["mean_visitor_count"] for cid, row in valid.items()},
        "reference_only": True,
        "whole_route_crowding": False,
    }


def _planar_distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    lat_scale = 111_132.0
    lng_scale = 111_320.0 * cos(radians((lat1 + lat2) / 2.0))
    return sqrt(((lat2 - lat1) * lat_scale) ** 2 + ((lng2 - lng1) * lng_scale) ** 2)


def nearby_sdot_sensors(
    points: Iterable[tuple[float, float]],
    *,
    radius_m: float = 200.0,
    locations_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return official S-DoT sensors within ``radius_m`` as reference_only metadata."""
    loc_file = resolve_sdot_locations_path(locations_path)
    if not loc_file.is_file():
        return []
    pts = list(points)
    if not pts:
        return []
    locations = load_sdot_locations(str(loc_file))
    found = []
    for code, info in locations.items():
        dist = min(_planar_distance_m(info["latitude"], info["longitude"], lat, lng) for lat, lng in pts)
        if dist <= radius_m:
            found.append({
                "sensor_code": code,
                "distance_m": round(dist, 1),
                "address": info["address"],
                "reference_only": True,
                "walk_coverage_upgraded": False,
            })
    found.sort(key=lambda item: item["distance_m"])
    return found


# ---------------------------------------------------------------------------
# 3. Seoul Living Population ORGN_CT — explicit non-250m-grid distinction
# ---------------------------------------------------------------------------


def audit_orgn_ct_zip(path: str | Path, *, max_rows: int | None = None) -> dict[str, Any]:
    """Audit an ORGN_CT ZIP and prove it is administrative-dong/origin, NOT 250m grid."""
    zip_path = Path(path)
    with zipfile.ZipFile(zip_path) as archive:
        csv_infos = [i for i in archive.infolist() if i.filename.lower().endswith(".csv")]
        if len(csv_infos) != 1:
            raise ValueError("unexpected_orgn_ct_zip_entries")
        info = csv_infos[0]
        with archive.open(info) as raw_stream:
            reader = csv.reader(io.TextIOWrapper(raw_stream, encoding="cp949", newline=""))
            header = next(reader, None)
            if not header or not ORGN_CT_REQUIRED_HEADERS.issubset(header):
                raise ValueError("unexpected_orgn_ct_schema")
            has_grid_col = any(("격자" in col or "집계구" in col or "GRID" in col.upper()) for col in header)
            col_counts: Counter[int] = Counter()
            dates: set[str] = set()
            hours: set[str] = set()
            dongs: set[str] = set()
            origins: set[str] = set()
            masked_cells = 0
            row_count = 0
            for row in reader:
                row_count += 1
                col_counts[len(row)] += 1
                if len(row) >= 6:
                    dates.add(row[0].strip())
                    hours.add(row[1].strip())
                    dongs.add(row[2].strip())
                    origins.add(row[4].strip())
                masked_cells += sum(1 for cell in row if cell.strip() == "*")
                if max_rows is not None and row_count >= max_rows:
                    break

    return {
        "file": zip_path.name,
        "inner_csv": info.filename,
        "uncompressed_bytes": info.file_size,
        "header_column_count": len(header),
        "data_column_counts": dict(col_counts),
        "has_trailing_extra_column": any(c == len(header) + 1 for c in col_counts),
        "is_250m_grid": False if not has_grid_col else True,
        "has_grid_id_column": has_grid_col,
        "spatial_unit": "administrative_dong_origin_residence",
        "distinguished_from": "OA-22850_250m_grid",
        "cannot_substitute_for_250m_grid": True,
        "rows_scanned": row_count,
        "dates": sorted(dates),
        "unique_hours": len(hours),
        "unique_dong_codes": len(dongs),
        "unique_origin_codes": len(origins),
        "masked_star_cells": masked_cells,
        "reference_only": True,
    }


def summarize_orgn_ct_dong_hourly(
    zip_paths: Iterable[str | Path],
    *,
    dong_code: str,
    hour: int | None = None,
) -> dict[str, Any]:
    """Stream ORGN_CT ZIP(s) for one administrative dong as historical origin context only."""
    target_dong = str(dong_code).strip()
    target_hour = f"{hour:02d}" if hour is not None else None
    totals_by_date_hour: dict[tuple[str, str], float] = defaultdict(float)
    by_origin: dict[str, float] = defaultdict(float)
    matched_rows = 0
    overflow_masked_rows = 0

    for zp in zip_paths:
        with zipfile.ZipFile(zp) as archive:
            info = next((i for i in archive.infolist() if i.filename.lower().endswith(".csv")), None)
            if info is None:
                continue
            with archive.open(info) as raw_stream:
                reader = csv.reader(io.TextIOWrapper(raw_stream, encoding="cp949", newline=""))
                header = next(reader, None)
                if not header or not ORGN_CT_REQUIRED_HEADERS.issubset(header):
                    raise ValueError("unexpected_orgn_ct_schema")
                for row in reader:
                    if len(row) < 6 or row[2].strip() != target_dong:
                        continue
                    if target_hour is not None and row[1].strip() != target_hour:
                        continue
                    raw_total = row[5].strip()
                    if not raw_total or raw_total == "*":
                        continue
                    if "#" in raw_total:
                        overflow_masked_rows += 1
                        continue
                    try:
                        pop = float(raw_total)
                    except ValueError:
                        continue
                    if not isfinite(pop) or pop < 0:
                        continue
                    matched_rows += 1
                    totals_by_date_hour[(row[0].strip(), row[1].strip())] += pop
                    by_origin[row[4].strip()] += pop

    top_origins = sorted(by_origin.items(), key=lambda kv: kv[1], reverse=True)[:5]
    return {
        "status": ("overflow_masked_partial" if overflow_masked_rows and matched_rows
                   else "historical_dong_origin_reference" if matched_rows else "unobserved"),
        "source": "seoul_living_pop_orgn_ct",
        "is_250m_grid": False,
        "spatial_unit": "administrative_dong_origin_residence",
        "distinguished_from": "OA-22850_250m_grid",
        "cannot_substitute_for_250m_grid": True,
        "reference_only": True,
        "dong_code": target_dong,
        "hour": target_hour,
        "matched_rows": matched_rows,
        "overflow_masked_rows": overflow_masked_rows,
        "has_total_overflow_masking": overflow_masked_rows > 0,
        "date_hour_totals": {f"{d}_{h}": round(v, 2) for (d, h), v in sorted(totals_by_date_hour.items())},
        "top_origin_codes": [{"origin_code": code, "sum_living_pop": round(val, 2)} for code, val in top_origins],
    }


# ---------------------------------------------------------------------------
# 4. Lightweight bundle status for API opt-in experimental responses
# ---------------------------------------------------------------------------


def step46_open_data_status(data_dir: str | Path | None = None) -> dict[str, Any]:
    """Fast presence/manifest summary for STEP 46 datasets (no full-ZIP scan)."""
    base = resolve_step45_dir(data_dir)
    if not base.is_dir():
        return {"installed": False, "line9_2026": "not_installed",
                "sdot_people": "not_installed", "orgn_ct_dong_origin": "not_installed"}
    line9_ok = (base / LINE9_PRIORITY_FILENAME).is_file()
    sdot_files = sorted(base.glob("S_DOT_PEOPLE_*.csv"))
    orgn_files = sorted(base.glob("250_ORGN_CT_*.zip"))
    manifest_path = base / "manifest.json"
    manifest_summary = None
    if manifest_path.is_file():
        try:
            manifest_summary = json.loads(manifest_path.read_text(encoding="utf-8")).get("validation_summary")
        except (OSError, ValueError):
            manifest_summary = None
    return {
        "installed": bool(line9_ok or sdot_files or orgn_files),
        "line9_2026": {
            "status": "available" if line9_ok else "not_installed",
            "priority_file": LINE9_PRIORITY_FILENAME,
            "role": "historical_line9_onboard_conditional_comparison",
            "distinguishes_local_express_and_direction": True,
        },
        "sdot_people": {
            "status": "available" if sdot_files else "not_installed",
            "file_count": len(sdot_files),
            "role": "historical_sensor_point_reference_only",
            "header_data_mismatch_handled": True,
            "missing_period_warning": "2026-11-17 16:38~2026-11-24 10:54 결측 포함" if sdot_files else None,
            "walk_coverage_upgraded": False,
        },
        "orgn_ct_dong_origin": {
            "status": "available" if orgn_files else "not_installed",
            "file_count": len(orgn_files),
            "is_250m_grid": False,
            "spatial_unit": "administrative_dong_origin_residence",
            "distinguished_from": "OA-22850_250m_grid",
            "role": "historical_dong_origin_reference_only",
        },
        "validation_summary": manifest_summary,
    }
