"""Summarize OA-22832 samples and official sensor/festival spatial coverage."""
import csv
import json
import math
import os
import urllib.request
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
XLSX = ROOT / "sdot_oa22832_sensor_positions_251113.xlsx"
FESTIVALS = Path(r"C:\Users\82109\Downloads\festivals_coords_20261130.csv")
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def xlsx_rows():
    with zipfile.ZipFile(XLSX) as z:
        strings = ET.fromstring(z.read("xl/sharedStrings.xml"))
        shared = ["".join(t.text or "" for t in si.findall(".//m:t", NS)) for si in strings]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        rows = []
        for row in sheet.findall(".//m:sheetData/m:row", NS):
            values = {}
            for cell in row.findall("m:c", NS):
                col = "".join(c for c in cell.attrib["r"] if c.isalpha())
                v = cell.find("m:v", NS)
                value = v.text if v is not None else ""
                if cell.attrib.get("t") == "s" and value:
                    value = shared[int(value)]
                values[col] = value
            rows.append(values)
        return rows


def haversine(lat1, lon1, lat2, lon2):
    r1, r2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    da = r2 - r1
    a = math.sin(da / 2) ** 2 + math.cos(r1) * math.cos(r2) * math.sin(dl / 2) ** 2
    return 6371000 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def main():
    rows = xlsx_rows()
    print("xlsx_first_rows", json.dumps(rows[:3], ensure_ascii=False))
    key = os.environ["SDOT_API_KEY"]
    batches = []
    for start, end in ((1, 1000), (1001, 2000)):
        url = f"http://openapi.seoul.go.kr:8088/{key}/json/sDoTPeople/{start}/{end}/"
        with urllib.request.urlopen(url, timeout=25) as response:
            doc = json.load(response)["sDoTPeople"]
        batches.extend(doc.get("row", []))
        print("api_page", start, end, doc.get("RESULT", {}).get("CODE"), doc.get("list_total_count"), len(doc.get("row", [])))
    latest = {}
    for row in batches:
        serial = str(row.get("SERIAL", ""))
        ts = row.get("SENSING_TIME", "")
        if serial and ts and (serial not in latest or ts > latest[serial]["SENSING_TIME"]):
            latest[serial] = row
    print("sample_unique_sensors", len(latest))
    print("sample_time_range", min(x["SENSING_TIME"] for x in batches), max(x["SENSING_TIME"] for x in batches))
    print("sample_latest_by_sensor", json.dumps(Counter(x["SENSING_TIME"][:10] for x in latest.values()), ensure_ascii=False))
    print("sample_serial_examples", list(latest)[:5])
    positions = {}
    for row in rows[1:]:
        try:
            serial = str(int(row.get("B", ""))).zfill(11)
            lat, lon = float(row["E"]), float(row["F"])
            if 37.0 < lat < 38.0 and 126.0 < lon < 128.0:
                positions[serial] = (lat, lon)
        except (ValueError, KeyError):
            continue
    matched = {s: r for s, r in latest.items() if s in positions}
    print("xlsx_position_rows", len(rows)-1, "valid_unique_positions", len(positions))
    print("serial_match", len(matched), "of", len(latest), "unmatched_examples", list(set(latest)-set(positions))[:8])
    now = datetime.now(timezone(timedelta(hours=9)))
    fresh = {s: r for s,r in matched.items() if 0 <= (now - datetime.strptime(r["SENSING_TIME"], "%Y-%m-%d_%H:%M:%S").replace(tzinfo=timezone(timedelta(hours=9)))).total_seconds() <= 3600}
    ages = sorted(round((now - datetime.strptime(r["SENSING_TIME"], "%Y-%m-%d_%H:%M:%S").replace(tzinfo=timezone(timedelta(hours=9)))).total_seconds()/60,1) for r in matched.values())
    print("query_time_kst",now.isoformat(timespec="seconds"),"within_60m",len(fresh),"age_min_median_max_minutes",(ages[0],ages[len(ages)//2],ages[-1]))
    with FESTIVALS.open(encoding="utf-8-sig", newline="") as f:
        festivals = [r for r in csv.DictReader(f) if r["region_code"] == "SEOUL" and r["category"] == "festival" and r["source_class_level2"] == "EV01" and r["review_status"] == "approved" and r["published_at"] and r["latitude"] and r["longitude"]]
    print("public_seoul_festivals", len(festivals))
    by_radius = {200: [], 500: [], 1000: []}
    nearest = []
    for festival in festivals:
        distances = sorted((haversine(float(festival["latitude"]), float(festival["longitude"]), *positions[s]), s) for s in matched)
        nearest.append((festival["festival_id"], distances[0][0] if distances else None))
        for radius in by_radius:
            inside = [s for d,s in distances if d <= radius]
            if inside:
                by_radius[radius].append((festival["festival_id"], len(inside)))
    print("coverage", json.dumps({r: {"festivals": len(v), "sensors_near_festivals": len(set(s for f in festivals for s,(lat,lon) in positions.items() if s in matched and haversine(float(f["latitude"]),float(f["longitude"]),lat,lon)<=r))} for r,v in by_radius.items()}))
    print("fresh_coverage", json.dumps({r: sum(any(haversine(float(f["latitude"]),float(f["longitude"]),*positions[s])<=r for s in fresh) for f in festivals) for r in by_radius}))
    print("nearest_distance_median_m", round(sorted(d for _,d in nearest if d is not None)[len(nearest)//2]))


if __name__ == "__main__":
    main()
