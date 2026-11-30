"""Offline analysis of this follow-up; previous festival snapshots are not DB input."""
import csv
import hashlib
import io
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"output/followup_crowd_evidence"
KST=timezone(timedelta(hours=9))
ledger=json.loads((OUT/"requests.json").read_text(encoding="utf-8"))
calls={r["label"]:r for r in ledger}
result={"requests":ledger,"citydata":{},"bus":{},"database":{"status":"HELD_CONFIG_MISSING","snapshot_used":False}}


def distance(lat,lng,lat2,lng2):
    lat,lng,lat2,lng2=map(math.radians,(lat,lng,lat2,lng2))
    a=math.sin((lat-lat2)/2)**2+math.cos(lat)*math.cos(lat2)*math.sin((lng-lng2)/2)**2
    return 2*6371008.8*math.asin(min(1,math.sqrt(a)))


areas=json.loads((ROOT/"backend/api/data/seoul_areas.json").read_text(encoding="utf-8"))["areas"]
station_areas=[{k:a[k] for k in ("area_code","area_name","category","centroid")} for a in areas if "역" in a["area_name"]]
result["area_inventory"]={"all_areas":len(areas),"station_named_area_count":len(station_areas),
                          "not_unique_station_count":True,"station_named_areas":station_areas}
for path in OUT.glob("citydata_POI*.txt"):
    root=ET.fromstring(path.read_text(encoding="utf-8"))
    called=datetime.fromisoformat(calls[path.stem]["started_kst"])
    pop_time=root.findtext(".//PPLTN_TIME")
    road_time=root.findtext(".//ROAD_TRAFFIC_TIME")
    flows=root.find(".//LIVE_SUB_PPLTN")
    station_rows=[{x.tag:x.text for x in s if len(x)==0} for s in root.iter("SUB_STTS") if s.find("SUB_STN_NM") is not None]
    road_rows=[]
    for n in root.iter():
        if n.find("LINK_ID") is not None:
            road_rows.append({x.tag:x.text for x in n if len(x)==0})
    result["citydata"][path.stem]={"code":root.findtext(".//RESULT.CODE"),"name":root.findtext(".//AREA_NM"),
        "area_code":root.findtext(".//AREA_CD"),"requested_kst":called.isoformat(),
        "population":{k:root.findtext(".//"+k) for k in ("AREA_CONGEST_LVL","AREA_PPLTN_MIN","AREA_PPLTN_MAX","PPLTN_TIME")},
        "population_age_seconds":round((called-datetime.strptime(pop_time,"%Y-%m-%d %H:%M").replace(tzinfo=KST)).total_seconds(),3),
        "station_rows":station_rows,"unique_station_names":sorted({r["SUB_STN_NM"] for r in station_rows}),
        "flows":{x.tag:x.text for x in flows} if flows is not None else None,
        "flow_observation_time":None,
        "road":{"level":root.findtext(".//ROAD_TRAFFIC_IDX"),"speed":root.findtext(".//ROAD_TRAFFIC_SPD"),
                "time":road_time,"age_seconds":round((called-datetime.strptime(road_time,"%Y-%m-%d %H:%M").replace(tzinfo=KST)).total_seconds(),3),
                "link_rows":len(road_rows),"example":road_rows[0] if road_rows else None}}

tree=ET.fromstring((OUT/"subwConfusion.txt").read_text(encoding="utf-8"))
result["subwConfusion"]={"code":tree.findtext("./RESULT/CODE"),"total_rows":int(tree.findtext("list_total_count")),
    "rows":[{n.tag:n.text for n in r} for r in tree.findall("row")],"observation_timestamp_present":False}

merged={}
pages=[]
for p in sorted(OUT.glob("bus_page_*.txt")):
    rows=json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(rows,list):
        pages.append({"label":p.stem,"error":rows})
        continue
    called=datetime.fromisoformat(calls[p.stem]["started_kst"])
    regs=[datetime.fromisoformat(r["regDt"]) for r in rows]
    for r in rows:
        merged[json.dumps(r,sort_keys=True)]=r
    pages.append({"label":p.stem,"count":len(rows),"camera_ids":sorted({r["cameraId"] for r in rows}),
        "station_ids":sorted({str(r["sttnId"]) for r in rows if r.get("sttnId")}),
        "min_registration_kst":min(regs).astimezone(KST).isoformat() if regs else None,
        "max_registration_kst":max(regs).astimezone(KST).isoformat() if regs else None,
        "newest_registration_age_seconds":round((called-max(regs)).total_seconds(),3) if regs else None,
        "registration_nondecreasing":all(a<=b for a,b in zip(regs,regs[1:])),
        "semantic_sha256":hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()})
rows=list(merged.values())
by_station=defaultdict(list)
offsets=[]
for r in rows:
    if r.get("sttnId"):
        by_station[str(r["sttnId"])].append(r)
    packet=datetime.strptime(f'{r["trsmYear"]}-{int(r["trsmMt"]):02}-{int(r["trsmDy"]):02} {str(r["trsmTm"]).zfill(6)}',"%Y-%m-%d %H%M%S").replace(tzinfo=KST)+timedelta(milliseconds=int(r["trsmMs"]))
    offsets.append(round((datetime.fromtimestamp(float(r["trsmUtcTime"])/1000,KST)-packet).total_seconds(),3))
old=json.loads((ROOT/"output/final_crowd_evidence/analysis.json").read_text(encoding="utf-8"))
old_matches={str(r["sttnId"]):r for r in old["bus_live_id_matches"]}
stations=[]
for sid,data in sorted(by_station.items()):
    latest=max(data,key=lambda r:datetime.fromisoformat(r["regDt"]))
    stations.append({"id":sid,"records":len(data),"codes":dict(Counter(str(r["itisCd"]) for r in data)),
        "latest_record":latest,"prior_official_match":old_matches.get(sid),
        "latest_registration_is_latest_measurement":False})
result["bus"]={"pages":pages,"distinct_rows":len(rows),"received_rows":sum(p.get("count",0) for p in pages),
               "camera_ids":sorted({r["cameraId"] for r in rows}),"valid_station_ids":sorted(by_station),
               "stations":stations,"utc_minus_assumed_kst":dict(Counter(offsets)),
               "missing_station_rows":sum(not r.get("sttnId") for r in rows)}

# Geographic demonstration for returned station facilities only, not current festival mapping.
master=list(csv.DictReader(io.StringIO((ROOT/"output/final_crowd_evidence/subway_master_csv.bin").read_text(encoding="utf-8-sig"),newline=None)))
def name(s):
    s=re.sub(r"\(.*?\)","",s)
    return "서울" if s in ("서울","서울역") else s
def line(s):
    return s.removesuffix("호선").removesuffix("선")
for data in result["citydata"].values():
    for station in data["station_rows"]:
        candidates=[m for m in master if name(m["역한글명칭"])==name(station["SUB_STN_NM"]) and line(m["호선명칭"])==line(station["SUB_STN_LINE"])]
        ranked=sorted([(distance(float(station["SUB_STN_Y"]),float(station["SUB_STN_X"]),float(m["환승역Y좌표"]),float(m["환승역X좌표"])),m) for m in candidates],key=lambda x:x[0])
        station["master_candidate"]={"code":ranked[0][1]["외구간_역_수"],"name":ranked[0][1]["역한글명칭"],
                                     "line":ranked[0][1]["호선명칭"],"distance_m":round(ranked[0][0],2)} if ranked else None

(OUT/"analysis.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print(json.dumps({"citydata":{k:{"name":v["name"],"population_age_seconds":v["population_age_seconds"],"station_rows":len(v["station_rows"]),"road":v["road"]} for k,v in result["citydata"].items()},
    "bus":{k:v for k,v in result["bus"].items() if k!="stations"},"station_named_area_count":len(station_areas)},ensure_ascii=False,indent=2))
