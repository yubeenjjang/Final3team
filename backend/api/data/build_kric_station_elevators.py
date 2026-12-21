"""받아 둔 KRIC 역사별 엘리베이터 JSON과 역 코드 XLSX로 정적 요약을 만든다."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

SOURCE_NAME = "국가철도공단 철도산업정보센터(KRIC) 역사별 엘리베이터 현황(이용허락범위 저작권표시)"
DEFAULT_OUTPUT = Path(__file__).resolve().with_name("kric_station_elevators.json")

_DIRECTION_RE = re.compile(r"([가-힣A-Za-z0-9.]+?(?:/[가-힣A-Za-z0-9.]+?)*)(?:방향|방면|방행)")
_PARENS_RE = re.compile(r"\([^()]*\)")
_ENTRANCE_RE = re.compile(r"번\s*(?:출입구|출구)|외부")
_TICKET_HALL_RE = re.compile(r"맞이방|대합실|게이트|표내는곳|개집표|환승통로")
_PLATFORM_LOCATION_RE = re.compile(r"승강장|(?:방향|방면|방행),?\d+-\d+,?(?:열차)?출입문")
_PLATFORM_DIRECTION_RE = re.compile(r"승강장|타는곳|출입문|(?:방향|방면|방행),?\d+-\d+")
_PLATFORM_BERTH_RE = re.compile(r"\d+-\d+|열차출입문")
_LINE_PREFIX_RE = re.compile(r"^[-,]*(\d+호선|(?:신분당|수인분당|경의중앙|경춘|서해|우이신설|신림)선|공항철도)")
_FLOOR_LABEL_RE = re.compile(r"(\((?:B?\d+F?|F\d+|\d+층)\)|(?:B?\d+F|F\d+|\d+층)\()", re.IGNORECASE)
_INTERNAL_ACCESS_RE = re.compile(r"게이트|표내는곳|개집표|개찰구|환승통로")
_AMBIGUOUS_ACCESS_RE = re.compile(r"게이트|개집표|개찰구|환승|연결통로")
_XLSX_NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value.translate(str.maketrans({"·": ".", "∙": "."})))


def _station_names(path: Path) -> set[str]:
    """제공된 XLSX의 역명과 저장소의 역 위치 자료에 쓰인 역명을 모은다."""
    with ZipFile(path) as archive:
        shared = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
        strings = ["".join(item.itertext()) for item in shared]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    positions_path = Path(__file__).with_name("seoul_metro_station_positions.json")
    positions = json.loads(positions_path.read_text(encoding="utf-8"))
    names = {_compact(_PARENS_RE.sub("", row["name"])) for row in positions["stations"]}
    for row in sheet.findall("x:sheetData/x:row", _XLSX_NS)[1:]:
        for cell in row.findall("x:c", _XLSX_NS):
            if re.fullmatch(r"F\d+", cell.get("r", "")) and cell.get("t") == "s":
                name = strings[int(cell.findtext("x:v", namespaces=_XLSX_NS))]
                names.add(_compact(_PARENS_RE.sub("", name)))
    return names


def _directions(position: str, station_names: set[str]) -> list[str]:
    """층·노선이 붙어 있는 방면 문구에서 역 코드표의 역명만 뽑는다."""
    position = _compact(position)
    directions = []
    tokens = (token for group in _DIRECTION_RE.findall(position) for token in group.split("/"))
    for token in tokens:
        # '서울역'처럼 역명이 실제로 역으로 끝나면 원래 이름을 먼저 확인한다.
        for start in range(len(token)):
            suffix = token[start:]
            if suffix in station_names:
                directions.append(suffix)
                break
            if suffix.endswith("역") and suffix[:-1] in station_names:
                directions.append(suffix[:-1])
                break
    return list(dict.fromkeys(directions))


def platform_directions(position: str, line: str, station_names: set[str]) -> list[str]:
    """해당 노선의 승강장과 연결 위치에서 방면을 읽는다."""
    line_key = line.removesuffix("선") if not line.endswith("호선") else line
    locations = [location for location in _FLOOR_LABEL_RE.split(_compact(position))[::2] if location]
    own_locations = []
    directions = []
    for location in locations:
        prefix = _LINE_PREFIX_RE.match(location)
        if prefix:
            label = prefix[1]
            label = label.removesuffix("선") if not label.endswith("호선") else label
            if label.replace("공항철도", "공항") != line_key.replace("공항철도", "공항"):
                continue
        own_locations.append(location)
        if not _PLATFORM_DIRECTION_RE.search(location):
            continue
        # 대합실이나 통로에서 승강장 쪽을 가리키는 표기에는 열차 위치가 없다.
        if (_TICKET_HALL_RE.search(location) or "개찰구" in location) and not _PLATFORM_BERTH_RE.search(location):
            continue
        directions.extend(_directions(location, station_names))

    # 두 연결 위치 중 한쪽에 승차 위치, 다른 쪽에 같은 노선의 방면이 적힐 수 있다.
    # 공용 게이트·환승통로의 방면은 연결된 승강장의 방면을 확정하지 못한다.
    if not directions and len(locations) == len(own_locations) == 2:
        for platform, access in (own_locations, own_locations[::-1]):
            if (
                _PLATFORM_LOCATION_RE.search(platform)
                and _PLATFORM_BERTH_RE.search(platform)
                and not _PLATFORM_DIRECTION_RE.search(access)
                and not _AMBIGUOUS_ACCESS_RE.search(access)
                and not _ENTRANCE_RE.search(access)
            ):
                return _directions(access, station_names)
    return list(dict.fromkeys(directions))


def _is_ground(exit_no: str, position: str, endpoints: tuple[tuple[str, Any], ...]) -> bool:
    ground_floors = [str(floor) for level, floor in endpoints if level == "지상"]
    if not ground_floors:
        return False
    entrance = _ENTRANCE_RE.search(position)
    if "승강장" in position and "외부" not in position and (_TICKET_HALL_RE.search(position) or not entrance):
        return False
    if not entrance and ("환승통로" in position or ("맞이방" in position and not exit_no)):
        return False
    return bool(exit_no) or "1" in ground_floors


def _has_ground_entrance(exit_no: str, floor_labels: list[str], locations: list[str]) -> bool:
    """지상층의 출입구 또는 출구 번호가 있는 맞이방을 확인한다."""
    return any(
        (_ENTRANCE_RE.search(location) or (
            exit_no and re.search(r"맞이방|대합실", location) and not _PLATFORM_LOCATION_RE.search(location)
        )) and not _INTERNAL_ACCESS_RE.search(location)
        for floor, location in zip(floor_labels, locations, strict=True)
        if floor.upper().strip("()") in {"1", "1F", "F1", "1층"}
    )


def summarize_stations(raw: dict[str, Any], station_names: set[str]) -> dict[str, Any]:
    stations = []
    for item in raw["stations"]:
        if item["result_code"] != "00":
            continue
        elevators = []
        platforms = []
        for row in item["elevators"]:
            position = row.get("dtlLoc") or ""
            if "직원용" in position:
                continue
            exit_no = str(row.get("exitNo") or "").strip()
            if exit_no == "/":
                exit_no = ""
            endpoints = tuple(
                (row.get(f"grndDvNm{side}"), row.get(f"runStinFlor{side}"))
                for side in ("Fr", "To")
            )
            section = "-".join(f"B{floor}" if level == "지하" else f"{floor}F" for level, floor in endpoints)
            entry = {"section": section, "use_yn": "", "available": True}
            first_location, *floor_details = _FLOOR_LABEL_RE.split(_compact(position))
            floor_labels = floor_details[::2]
            locations = floor_details[1::2]
            platform_locations = [
                location for location in (first_location, *locations) if _PLATFORM_LOCATION_RE.search(location)
            ]
            ground = _is_ground(exit_no, position, endpoints)
            if not ground and platform_locations and any(level == "지상" and str(floor) == "1" for level, floor in endpoints):
                ground = _has_ground_entrance(exit_no, floor_labels, locations)
            if ground:
                exit_label = f"{exit_no}번 출입구" if exit_no else position
                elevators.append({"exit": exit_label, **entry})
            if not ground or platform_locations:
                platforms.append({
                    "position": position,
                    **entry,
                    "directions": platform_directions(position, item["lnNm"], station_names),
                })
        stations.append({
            "operator_code": item["railOprIsttCd"],
            "operator": item["railOprIsttNm"],
            "line_code": item["lnCd"],
            "line": item["lnNm"],
            "station_code": item["stinCd"],
            "station": item["stinNm"],
            "elevators": elevators,
            "platform_elevators": platforms,
        })

    return {
        "source": SOURCE_NAME,
        "fetched_at": raw["fetched_at"],
        "station_code_file": raw["station_code_file"],
        "total_source_stations": len(raw["stations"]),
        "station_count": len(stations),
        "stations": stations,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="KRIC 역사별 엘리베이터 요약 JSON 생성")
    parser.add_argument("input", type=Path, help="KRIC 역사별 엘리베이터 원본 JSON")
    parser.add_argument("station_codes", type=Path, help="KRIC 운영기관 역사 코드정보 XLSX")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    raw = json.loads(args.input.read_text(encoding="utf-8"))
    summary = summarize_stations(raw, _station_names(args.station_codes))
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {summary['station_count']} stations -> {args.output}")


if __name__ == "__main__":
    main()
