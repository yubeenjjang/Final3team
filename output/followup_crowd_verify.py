"""Bounded follow-up only. No service imports, route API, or database mutations."""
import argparse
import getpass
import hashlib
import json
import time
from pathlib import Path

import final_crowd_verify as base

base.OUT = base.ROOT / "output/followup_crowd_evidence"
base.OUT.mkdir(exist_ok=True)
PRESERVE = [base.ROOT / "output/통합_혼잡지도_추가API_최종검증결과.md"]
PRESERVE += [p for p in (base.ROOT / "output/final_crowd_evidence").glob("*") if p.is_file()]


def inventory():
    base.save("preserved_hashes.json", {str(p.relative_to(base.ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in PRESERVE})
    base.save("call_plan.json", {
        "created_kst": base.now(), "authenticated_limit": 7,
        "seoul": ["citydata/POI033", "citydata/POI014", "subwConfusion/1/5"],
        "bus": {"maximum_calls": 4,"pages": [1,2,3,4],"numOfRows":100,"min_interval_s":30,
                "stop": ["http_or_api_error", "empty_page", "short_page", "identical_page"]},
        "public_documents_maximum":3,
        "prohibited": ["TMAP", "Kakao routing", "crosswalk", "parking-specific API", "database writes"],
    })
    fields = ("DB_HOST","DB_NAME","DB_USER_USERNAME","DB_USER_PASSWORD")
    missing = [k for k in fields if not base.ENV.get(k)]
    base.save("database_status.json", {"checked_kst":base.now(), "missing_fields":missing,
               "status":"HELD_CONFIG_MISSING" if missing else "CONFIGURED_NOT_QUERIED",
               "database_connected":False,"snapshot_substituted":False})
    print(json.dumps({"missing_db_fields":missing,"seoul_key_present":bool(base.ENV.get("SEOUL_OPEN_API_KEY"))}))


def seoul():
    key = base.ENV.get("SEOUL_OPEN_API_KEY")
    if not key:
        base.save("seoul_status.json",{"status":"KEY_MISSING"})
        return
    for code in ("POI033","POI014"):
        base.request("citydata_"+code, f"http://openapi.seoul.go.kr:8088/{key}/xml/citydata/1/1/{code}",credential=True)
    base.request("subwConfusion",f"http://openapi.seoul.go.kr:8088/{key}/xml/subwConfusion/1/5/",credential=True)


def documents():
    for label,url in (
        ("bus_spec","https://t-data.seoul.go.kr/category/dataviewopenapi.do?data_id=10111"),
        ("citydata_spec","https://data.seoul.go.kr/dataList/openApiView.do?infId=OA-21285&srvType=A"),
        ("confusion_spec","https://data.seoul.go.kr/dataList/openApiView.do?infId=OA-12928&srvType=A"),
    ):
        base.request(label,url)


def bus():
    key = base.ENV.get("TDATA_API_KEY") or getpass.getpass("T-DATA key (hidden, memory only): ").strip()
    if not key:
        base.save("bus_status.json",{"status":"HELD_KEY_MISSING","calls":0})
        return
    base.SECRETS.append(key)
    seen = set()
    result = {"calls":0,"stopped":"BUDGET_REACHED","key_persisted":False}
    for page in range(1,5):
        body,entry = base.request("bus_page_"+str(page),
            "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xBusStationCrowdedInformation/1.0/",
            params={"apiKey":key,"type":"json","pageNo":page,"numOfRows":100},credential=True)
        result["calls"] += 1
        if entry.get("http") != 200:
            result["stopped"]="HTTP_OR_NETWORK_ERROR"
            break
        try:
            rows = json.loads(body)
        except Exception:
            result["stopped"]="INVALID_JSON"
            break
        if not isinstance(rows,list):
            result["stopped"]="API_ERROR_OR_UNEXPECTED_SCHEMA"
            break
        digest=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
        if digest in seen:
            result["stopped"]="IDENTICAL_PAGE"
            break
        seen.add(digest)
        if len(rows)<100:
            result["stopped"]="EMPTY_PAGE" if not rows else "SHORT_PAGE"
            break
        if page < 4:
            time.sleep(30)
    base.save("bus_status.json",result)
    print(json.dumps(result))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("phase",choices=("inventory","seoul","documents","bus"))
    globals()[parser.parse_args().phase]()
