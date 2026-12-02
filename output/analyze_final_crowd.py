"""Offline evidence analysis; no network or DB writes."""
import csv
import hashlib
import io
import json
import math
import statistics
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/final_crowd_evidence"
KST = timezone(timedelta(hours=9))


def dump(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def csv_rows(path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return list(csv.DictReader(io.StringIO(raw.decode(encoding), newline=None)))
        except UnicodeDecodeError:
            pass
    raise ValueError("Unknown CSV encoding")


def xlsx_rows(path):
    # Read-only extraction of existing official reference; no spreadsheet editing.
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        strings = []
        if "xl/sharedStrings.xml" in z.namelist():
            strings = ["".join(t.itertext()) for t in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("s:si", ns)]
        table = []
        for row in ET.fromstring(z.read("xl/worksheets/sheet1.xml")).findall("s:sheetData/s:row", ns):
            cells = {}
            for c in row.findall("s:c", ns):
                col = "".join(x for x in c.attrib["r"] if x.isalpha())
                n = 0
                for char in col:
                    n = n * 26 + ord(char) - 64
                v = c.find("s:v", ns)
                text = v.text if v is not None else "".join(c.find("s:is", ns).itertext()) if c.find("s:is", ns) is not None else ""
                cells[n - 1] = strings[int(text)] if c.attrib.get("t") == "s" else text
            table.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
    header = table[0]
    return [dict(zip(header, row)) for row in table[1:]]


def distance(lat, lng, lat2, lng2):
    lat, lng, lat2, lng2 = map(math.radians, (lat, lng, lat2, lng2))
    a = math.sin((lat2-lat)/2)**2 + math.cos(lat)*math.cos(lat2)*math.sin((lng2-lng)/2)**2
    return 6371008.8 * 2 * math.asin(min(1, math.sqrt(a)))


ledger = json.loads((OUT / "requests.json").read_text(encoding="utf-8"))
lookup = {r["label"]: r for r in ledger}
summary = {"requests": ledger, "tdata": {}, "subway": {}}
live = {}
for kind in ("bus", "crosswalk"):
    samples = []
    merged = {}
    raw = []
    for number in (1, 2, 3):
        label = f"{kind}_live_{number}"
        path = OUT / (label + ".txt")
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            samples.append({"label": label, "error_response": data})
            continue
        raw += data
        for row in data:
            merged[json.dumps(row, sort_keys=True, ensure_ascii=False)] = row
        regs = [datetime.fromisoformat(r["regDt"]) for r in data if r.get("regDt")]
        called = datetime.fromisoformat(lookup[label]["started_kst"])
        offsets = []
        for r in data:
            s = f'{r["trsmYear"]}-{int(r["trsmMt"]):02}-{int(r["trsmDy"]):02} {str(r["trsmTm"]).zfill(6)}'
            part = datetime.strptime(s, "%Y-%m-%d %H%M%S").replace(tzinfo=KST) + timedelta(milliseconds=int(r["trsmMs"]))
            offsets.append(round((datetime.fromtimestamp(float(r["trsmUtcTime"])/1000, KST)-part).total_seconds(), 3))
        samples.append({"label": label, "page": lookup[label]["params"]["pageNo"], "requested_kst": called.isoformat(),
                        "rows": len(data), "cameras": len({r["cameraId"] for r in data}),
                        "valid_station_ids": sorted({r.get("sttnId") for r in data if r.get("sttnId")}),
                        "registration_min_kst": min(regs).astimezone(KST).isoformat() if regs else None,
                        "registration_max_kst": max(regs).astimezone(KST).isoformat() if regs else None,
                        "newest_registration_age_seconds": round((called-max(regs)).total_seconds(),3) if regs else None,
                        "utc_minus_assumed_kst_seconds": dict(Counter(offsets)),
                        "semantic_sha256": hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()})
    rows = list(merged.values())
    live[kind] = rows
    if not rows:
        summary["tdata"][kind] = {"samples": samples}
        continue
    by_camera = defaultdict(set)
    for r in rows:
        by_camera[r["cameraId"]].add((r["detcLat"],r["detcLot"]))
    fields = sorted(set().union(*(r.keys() for r in rows)))
    groups = defaultdict(list)
    for r in rows:
        groups[(r["cameraId"],r["trsmUtcTime"])].append(r)
    summary["tdata"][kind] = {"samples": samples, "received": len(raw), "distinct_rows": len(rows),
        "camera_count": len(by_camera), "camera_coordinate_counts": {k:len(v) for k,v in by_camera.items()},
        "coordinates": len({(r["detcLat"],r["detcLot"]) for r in rows}), "fields": fields,
        "itis": dict(Counter(str(r["itisCd"]) for r in rows)),
        "null_counts": {f:sum(r.get(f) in (None,"") for r in rows) for f in fields},
        "intersection_ids": sorted({str(r.get("itstId") or r.get("itstCd")) for r in rows if r.get("itstId") or r.get("itstCd")}),
        "simultaneous_multirow_groups": sum(len(g)>1 for g in groups.values()),
        "objDetcCnt_range": [min(r["objDetcCnt"] for r in rows),max(r["objDetcCnt"] for r in rows)] if kind=="crosswalk" else None,
        "example": rows[0]}

for path in sorted(OUT.glob("subway_*.txt")):
    tree = ET.fromstring(path.read_text(encoding="utf-8"))
    rows = [{x.tag:x.text for x in item} for item in tree.findall(".//item")]
    hours = defaultdict(lambda: [0,0,0])
    for row in rows:
        h = row["pasngHr"]
        hours[h][0] += int(row["rideNope"])
        hours[h][1] += int(row["gffNope"])
        hours[h][2] += 1
    summary["subway"][path.stem] = {"code": tree.findtext(".//resultCode") or tree.findtext(".//CODE"),
        "message": tree.findtext(".//resultMsg") or tree.findtext(".//MESSAGE"),
        "total_count": tree.findtext(".//totalCount"), "rows": len(rows), "example": rows[0] if rows else None,
        "stations": sorted({(r["stnCd"],r["stnNo"],r["stnNm"],r["lineNm"]) for r in rows}),
        "hours": dict(sorted(hours.items())), "fields": sorted(rows[0]) if rows else []}

# Facility master: retain IDs as text and preserve ARS leading zeros.
bus_path = ROOT / "output/bus3_reference/서울시버스정류소위치정보_20261102.xlsx"
bus_original = xlsx_rows(bus_path)
bus = []
for r in bus_original:
    try:
        bus.append({"id":r["ARS_ID"].zfill(5), "node_id":r["NODE_ID"], "name":r["정류소명"], "lat":float(r["Y좌표"]),"lng":float(r["X좌표"])})
    except (KeyError,ValueError):
        pass
subway_original = csv_rows(OUT / "subway_master_csv.bin")
subway = []
for r in subway_original:
    try:
        lat,lng = float(r["환승역Y좌표"]),float(r["환승역X좌표"])
        if 33 <= lat <= 39 and 124 <= lng <= 132:
            subway.append({"id":r["외구간_역_수"],"name":r["역한글명칭"],"line":r["호선명칭"],"lat":lat,"lng":lng})
    except (KeyError,ValueError):
        pass
summary["masters"] = {"bus_rows":len(bus_original),"bus_valid_coordinates":len(bus),
                      "bus_sha256":hashlib.sha256(bus_path.read_bytes()).hexdigest(),
                      "subway_rows":len(subway_original),"subway_valid_coordinates":len(subway),
                      "subway_unique_names":len({r["name"] for r in subway}),
                      "subway_missing_coordinates":len(subway_original)-len(subway)}
stations = {r["id"]:r for r in bus}
mapping = []
for key in sorted({(r.get("sttnId"),r["detcLat"],r["detcLot"]) for r in live["bus"] if r.get("sttnId")}):
    sid,lat,lng = key
    match = stations.get(str(sid).zfill(5))
    mapping.append({"sttnId":sid,"lat":lat,"lng":lng,"official":match,
                    "distance_m":round(distance(lat,lng,match["lat"],match["lng"]),2) if match else None})
summary["bus_live_id_matches"] = mapping

snapshot = json.loads((ROOT / "backend/api/data/seoul_crowd_mapping.json").read_text(encoding="utf-8"))
festivals = snapshot["festivals"]
sources = {"bus_stop_master":bus, "subway_station_master":subway}
for kind in ("bus","crosswalk"):
    sources[kind+"_live_event_coordinates"] = [{"lat":r["detcLat"],"lng":r["detcLot"],"id":r["cameraId"],
                                               "sttnId":r.get("sttnId"),"itstId":r.get("itstId")} for r in live[kind]]
    historical = csv_rows(OUT / (kind+"_historical_csv_network_retry.bin"))
    sources[kind+"_historical_event_coordinates"] = [{"lat":float(r["detcLat"]),"lng":float(r["detcLot"]),"id":r["cameraId"]} for r in historical]
    summary[kind+"_historical"] = {"rows":len(historical), "cameras":len({r["cameraId"] for r in historical}),
        "registration_min":min(r["regDt"] for r in historical),"registration_max":max(r["regDt"] for r in historical)}
results = []
for f in festivals:
    row = {k:f[k] for k in ("festival_id","name","lat","lng","address")}
    for name,points in sources.items():
        ranked = sorted(((distance(f["lat"],f["lng"],p["lat"],p["lng"]),p) for p in points),key=lambda x:x[0])
        near = [(d,p) for d,p in ranked if d <= 500]
        unique = {(p.get("id"),p["lat"],p["lng"]) for d,p in near}
        row[name] = {"within_500m_unique_points":len(unique),"nearest_m":round(ranked[0][0],2) if ranked else None,
                     "nearest":ranked[0][1] if ranked else None,
                     "nearby":[{**p,"distance_m":round(d,2)} for d,p in near if name.endswith("master")]}
    results.append(row)
summary["snapshot_mapping"] = {"source_date":snapshot["sources"]["festivals"].get("completed_at"),"denominator":len(festivals),
    "NOT_CURRENT_DATABASE":True,"coverage_500m":{s:{"count":sum(r[s]["within_500m_unique_points"]>0 for r in results),
    "percent":round(sum(r[s]["within_500m_unique_points"]>0 for r in results)/len(results)*100,2)} for s in sources},
    "representatives":[r for r in results if any(n in r["name"] for n in ("서울빛초롱","청계천의 빛","서울뮤직페스티벌","서울프린지","남산 나이트"))]}
dump("festival_snapshot_mapping.json",results)
dump("analysis.json",summary)
print(json.dumps({"tdata":{k:{f:v for f,v in x.items() if f not in ("fields","example","null_counts")} for k,x in summary["tdata"].items()},
                  "subway":summary["subway"],"masters":summary["masters"],"bus_matches":mapping,
                  "coverage":summary["snapshot_mapping"]["coverage_500m"],
                  "representative_names":[r["name"] for r in summary["snapshot_mapping"]["representatives"]]},ensure_ascii=False,indent=2))
