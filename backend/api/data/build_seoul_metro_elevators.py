"""서울교통공사 승강기 원본 JSON에서 역별 지상·승강장 엘리베이터 요약표를 생성한다.

지상까지 가는 엘리베이터 판정 규칙:
1. ``ELVTR_SE == "EV"``인 엘리베이터만 포함한다.
   - ``ES``(에스컬레이터), ``WL``(휠체어리프트), ``MW``(무빙워크)는 제외한다.
   - 휠체어리프트는 엘리베이터로 취급하지 않는다.
2. 운행 구간(``OPR_SEC``)을 ``-``, ``~``, ``,``, ``/``로 나눈 층 표기에
   ``1F`` 또는 ``F1``이 포함되면 지상 연결 엘리베이터로 판정한다.
   - 지하역의 ``B1-1F``, ``B2-1F``, ``B2-B1-1F`` 등과
     지상·고가역의 ``1F-2F``, ``1F-3F`` 등을 모두 포함한다.
3. ``INSTL_PSTN``에 ``환승통로``가 들어가고 ``ELVTR_NM``에 ``내부``가 포함된
   내부 환승 전용 엘리베이터(예: 이촌(4) 경의선-4호선 내부엘리베이터)는
   지상 출입구 엘리베이터에서 제외한다.
4. ``USE_YN == "사용가능"``이면 ``available: true``, 그 외(``"보수중"`` 등)는
   ``available: false``로 기록한다.
5. 지상 엘리베이터가 0대인 서울교통공사 역도 빈 목록(``elevators: []``)으로
   모두 보존해 "없음(none)"과 "서울교통공사 1~8호선 외(unknown)"를 구분한다.
6. 지상 연결로 분류되지 않은 EV는 내부 환승통로를 포함해 ``platform_elevators``에 보존한다.

사용 예:
    python backend/api/data/build_seoul_metro_elevators.py \\
        /path/to/SeoulMetroFaciInfo_dir
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

SOURCE_LABEL = "서울교통공사 승강기 가동현황 (SeoulMetroFaciInfo, 공공누리)"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "seoul_metro_elevators.json"

_STN_CD_PREFIX_TO_LINE: dict[str, str] = {
    "01": "1호선",
    "02": "2호선",
    "03": "3호선",
    "04": "4호선",
    "25": "5호선",
    "26": "6호선",
    "27": "7호선",
    "28": "8호선",
}
_LINE_SUFFIX_RE = re.compile(r"\(([1-8])\)$")
_FLOOR_SPLIT_RE = re.compile(r"[-~,/]+")
_EXIT_IN_NAME_RE = re.compile(r"(\d+(?:[-,]\d+)?번\s*출입구|\d+(?:[-,]\d+)?번\s*출구)")
_DIRECTION_RE = re.compile(r"([가-힣A-Za-z][가-힣A-Za-z0-9]*(?:\s+[가-힣A-Za-z][가-힣A-Za-z0-9]*)*?)\s*방면")
_PLATFORM_NUMBER_RE = re.compile(r"\d+\s*-\s*\d+")
_PAREN_LABEL_RE = re.compile(r"\((?![^()]*방면)[^()]*\)")


def clean_station_name(raw_name: str) -> str:
    """'서울역(1)' 같은 괄호 호선 표기를 제거한 역 이름을 돌려준다."""
    return _LINE_SUFFIX_RE.sub("", raw_name.strip()).strip()


def infer_line(station_code: str, raw_name: str) -> str | None:
    """역 코드 접두사(01~04, 25~28) 또는 괄호 표기에서 1~8호선을 추출한다."""
    code = (station_code or "").strip()
    if len(code) >= 2 and code[:2] in _STN_CD_PREFIX_TO_LINE:
        return _STN_CD_PREFIX_TO_LINE[code[:2]]
    match = _LINE_SUFFIX_RE.search((raw_name or "").strip())
    if match:
        return f"{match.group(1)}호선"
    return None


def is_ground_elevator(row: dict[str, Any]) -> bool:
    """원본 행이 지상 연결 엘리베이터(EV)인지 판정한다."""
    if str(row.get("ELVTR_SE") or "").strip().upper() != "EV":
        return False

    opr_sec = str(row.get("OPR_SEC") or "").strip().upper()
    floors = [token.strip() for token in _FLOOR_SPLIT_RE.split(opr_sec) if token.strip()]
    if "1F" not in floors and "F1" not in floors:
        return False

    position = str(row.get("INSTL_PSTN") or "").strip()
    name = str(row.get("ELVTR_NM") or "").strip()
    if "환승통로" in position and "내부" in name:
        return False

    return True


def extract_exit_label(row: dict[str, Any]) -> str:
    """출입구/위치 표시 문구를 정리한다."""
    position = " ".join(str(row.get("INSTL_PSTN") or "").split())
    if position and ("출입구" in position or "출구" in position):
        return position
    name = " ".join(str(row.get("ELVTR_NM") or "").split())
    match = _EXIT_IN_NAME_RE.search(name)
    if match:
        label = match.group(1)
        if label.endswith("출구") and not label.endswith("출입구"):
            label = label[:-2] + "출입구"
        return label
    return position or "출입구 정보 없음"


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """SeoulMetroFaciInfo 원본 행 목록을 역·호선 단위 요약 구조로 변환한다."""
    station_meta: dict[tuple[str, str], tuple[str, str]] = {}
    elevators_by_station: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    platforms_by_station: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_name = str(row.get("STN_NM") or "").strip()
        station_code = str(row.get("STN_CD") or "").strip()
        if not raw_name:
            continue
        line = infer_line(station_code, raw_name)
        if line is None:
            continue
        station = clean_station_name(raw_name)
        key = (station_code, raw_name)
        station_meta.setdefault(key, (station, line))
        if str(row.get("ELVTR_SE") or "").strip().upper() != "EV":
            continue
        use_yn = str(row.get("USE_YN") or "").strip()
        entry = {
            "section": str(row.get("OPR_SEC") or "").strip(),
            "use_yn": use_yn,
            "available": use_yn == "사용가능",
        }
        if is_ground_elevator(row):
            elevators_by_station[key].append({"exit": extract_exit_label(row), **entry})
        else:
            position = str(row.get("INSTL_PSTN") or "")
            labels = _PLATFORM_NUMBER_RE.sub("|", _PAREN_LABEL_RE.sub("", position))
            directions = ("".join(label.split()) for label in _DIRECTION_RE.findall(labels))
            platforms_by_station[key].append({
                "position": position,
                **entry,
                "directions": list(dict.fromkeys(directions)),
            })

    stations: list[dict[str, Any]] = []
    for key in sorted(station_meta, key=lambda item: (item[0], item[1])):
        station_code, raw_name = key
        station, line = station_meta[key]
        elevators = sorted(
            elevators_by_station[key],
            key=lambda item: (not item["available"], item["exit"], item["section"]),
        )
        stations.append({
            "station_code": station_code,
            "station": station,
            "raw_name": raw_name,
            "line": line,
            "elevators": elevators,
            "platform_elevators": platforms_by_station[key],
        })

    return {
        "source": SOURCE_LABEL,
        "total_source_rows": len(rows),
        "station_count": len(stations),
        "stations": stations,
    }


def load_raw_rows(input_dir: Path) -> list[dict[str, Any]]:
    """입력 폴더의 SeoulMetroFaciInfo*.json 파일에서 원본 행을 모두 읽는다."""
    files = sorted(
        input_dir.glob("SeoulMetroFaciInfo*.json"),
        key=lambda path: [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path.name)],
    )
    if not files:
        raise FileNotFoundError(f"SeoulMetroFaciInfo*.json 파일을 찾지 못했습니다: {input_dir}")

    rows: list[dict[str, Any]] = []
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        body = payload.get("SeoulMetroFaciInfo")
        if not isinstance(body, dict) or not isinstance(body.get("row"), list):
            raise ValueError(f"SeoulMetroFaciInfo.row 형식이 올바르지 않습니다: {path}")
        rows.extend(body["row"])
    return rows


def build_file(input_dir: Path, output_path: Path = DEFAULT_OUTPUT) -> dict[str, Any]:
    """원본 폴더를 읽어 요약 JSON 파일을 저장하고 결과를 반환한다."""
    rows = load_raw_rows(input_dir)
    summary = summarize_rows(rows)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="서울교통공사 지상·승강장 엘리베이터 요약 JSON 생성")
    parser.add_argument("input_dir", type=Path, help="SeoulMetroFaciInfo_*.json이 있는 폴더")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"출력 JSON 경로 (기본: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args()
    summary = build_file(args.input_dir, args.output)
    ground_total = sum(len(item["elevators"]) for item in summary["stations"])
    platform_total = sum(len(item["platform_elevators"]) for item in summary["stations"])
    print(
        f"Saved {summary['station_count']} stations ({ground_total} ground EVs, {platform_total} platform EVs "
        f"from {summary['total_source_rows']} rows) -> {args.output}"
    )


if __name__ == "__main__":
    main()
