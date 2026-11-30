"""Build the checked-in subway position index from the official T-DATA CSV.

Usage: python backend/api/data/build_metro_station_master.py PATH_TO_OFFICIAL_CSV
"""

import argparse
import csv
import json
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent / "seoul_metro_station_positions.json"


def build(source: Path) -> dict[str, object]:
    with source.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    stations = []
    for row in rows:
        lat = float(row["환승역Y좌표"])
        lng = float(row["환승역X좌표"])
        if not (33 <= lat <= 39 and 124 <= lng <= 132):
            raise ValueError("역 좌표가 수도권 범위를 벗어났습니다.")
        stations.append({"station_id": row["외구간_역_수"].strip(),
                         "name": row["역한글명칭"].strip(), "line": row["호선명칭"].strip(),
                         "lat": lat, "lng": lng})
    if len(stations) != 784 or len({(s["name"], s["line"]) for s in stations}) != 784:
        raise ValueError("검증한 784개 역·호선 행과 다릅니다.")
    stations.sort(key=lambda station: (station["station_id"], station["name"]))
    return {"source": "T-DATA 지하철 역 좌표 마스터 (2026-11-29 보존 파일)",
            "scope": "수도권 포함; 역·호선 784행", "stations": stations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    document = build(args.source)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(document['stations'])} station-line rows")
