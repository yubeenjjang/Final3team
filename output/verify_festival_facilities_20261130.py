"""Map the 2026-11-30 public Seoul festival snapshot to preserved facility masters."""

import csv
import io
import json
import math
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
CSV = Path(r"C:\Users\82109\Downloads\festivals_coords_20261130.csv")
BUS = ROOT / "output/bus3_reference/서울시버스정류소위치정보_20261102.xlsx"
METRO = ROOT / "output/final_crowd_evidence/subway_master_csv.bin"
BUS_SAMPLE = ROOT / "output/final_crowd_evidence"
OUT = ROOT / "output/festival_facilities_20261130.json"


def xlsx_rows(path):
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(cell.itertext()) for cell in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("s:si", ns)]
        table = []
        for row in ET.fromstring(archive.read("xl/worksheets/sheet1.xml")).findall("s:sheetData/s:row", ns):
            cells = {}
            for cell in row.findall("s:c", ns):
                col = 0
                for char in cell.attrib["r"]:
                    if not char.isalpha():
                        break
                    col = col * 26 + ord(char) - 64
                value = cell.find("s:v", ns)
                raw = value.text if value is not None else ""
                cells[col - 1] = strings[int(raw)] if cell.attrib.get("t") == "s" else raw
            table.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
    return [dict(zip(table[0], row)) for row in table[1:]]


def distance(lat, lng, lat2, lng2):
    lat, lng, lat2, lng2 = map(math.radians, (lat, lng, lat2, lng2))
    value = math.sin((lat2 - lat) / 2) ** 2 + math.cos(lat) * math.cos(lat2) * math.sin((lng2 - lng) / 2) ** 2
    return 6371008.8 * 2 * math.asin(min(1, math.sqrt(value)))


def nearby(lat, lng, points):
    matches = [(distance(lat, lng, point["lat"], point["lng"]), point) for point in points]
    close = sorted(((d, p) for d, p in matches if d <= 500), key=lambda item: item[0])
    closest = min(matches, key=lambda pair: pair[0]) if matches else None
    return {"within_500m_rows": len(close),
            "within_500m_unique_points": len({(p["lat"], p["lng"]) for _, p in close}),
            "nearest_m": round(closest[0], 2) if closest else None,
            "nearby": [{**point, "distance_m": round(d, 2)} for d, point in close]}


def main():
    with CSV.open(encoding="utf-8-sig", newline="") as file:
        festivals = [row for row in csv.DictReader(file)
                     if row["region_code"] == "SEOUL" and row["category"] == "festival"
                     and row["source_class_level2"] == "EV01" and row["review_status"] == "approved"
                     and row["published_at"]]
    bus = [{"ars_id": row["ARS_ID"].zfill(5), "node_id": row["NODE_ID"], "name": row["정류소명"],
            "lat": float(row["Y좌표"]), "lng": float(row["X좌표"])} for row in xlsx_rows(BUS)]
    raw = METRO.read_bytes()
    for encoding in ("utf-8-sig", "cp949"):
        try:
            metro_rows = list(csv.DictReader(io.StringIO(raw.decode(encoding), newline=None)))
            break
        except UnicodeDecodeError:
            continue
    metro = [{"station_id": row["외구간_역_수"], "name": row["역한글명칭"], "line": row["호선명칭"],
              "lat": float(row["환승역Y좌표"]), "lng": float(row["환승역X좌표"])}
             for row in metro_rows if row["환승역Y좌표"] and row["환승역X좌표"]]
    observed_ids = set()
    for n in (1, 2, 3):
        for row in json.loads((BUS_SAMPLE / f"bus_live_{n}.txt").read_text(encoding="utf-8")):
            if row.get("sttnId"):
                observed_ids.add(str(row["sttnId"]).zfill(5))
    results = []
    counts = Counter()
    for festival in festivals:
        lat, lng = float(festival["latitude"]), float(festival["longitude"])
        bus_match = nearby(lat, lng, bus)
        metro_match = nearby(lat, lng, metro)
        sample_ids = sorted({point["ars_id"] for point in bus_match["nearby"] if point["ars_id"] in observed_ids})
        counts["bus_within_500m"] += bool(bus_match["nearby"])
        counts["metro_within_500m"] += bool(metro_match["nearby"])
        counts["historical_bus_sample_id_within_500m"] += bool(sample_ids)
        results.append({"festival_id": festival["festival_id"], "title": festival["title"],
                        "bus_stop_master": bus_match, "metro_station_master": metro_match,
                        "historical_bus_sample_ids": sample_ids})
    report = {"public_seoul_festivals": len(festivals), "radius_m": 500,
              "bus_master_rows": len(bus), "metro_master_rows": len(metro),
              "historical_bus_sample_unique_ids": len(observed_ids),
              "counts": dict(counts), "current_bus_platform_observation_count": None,
              "current_metro_internal_observation_count": None,
              "festivals": results}
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "festivals"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
