"""Read-only, isolated verification. Never imports service code or calls TMAP.

Run phases explicitly; credentials are loaded from .env/process and never saved.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import getpass
import io
import json
import math
import os
import re
import time
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output" / "final_crowd_evidence"
OUT.mkdir(exist_ok=True)
KST = timezone(timedelta(hours=9))
ENV = {**dotenv_values(ROOT / ".env"), **os.environ}
SECRETS = [str(v) for k, v in ENV.items() if v and any(s in k.upper() for s in ("KEY", "PASSWORD", "TOKEN", "DSN"))]
SESSION = requests.Session()
SESSION.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
SESSION.mount("http://", requests.adapters.HTTPAdapter(max_retries=0))


def now():
    return datetime.now(KST).isoformat()


def clean(text):
    for secret in SECRETS:
        text = text.replace(secret, "[REDACTED]")
    return text


def save(name, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    (OUT / name).write_text(clean(text) + "\n", encoding="utf-8")


def request(label, url, params=None, credential=False):
    ledger_file = OUT / "requests.json"
    ledger = json.loads(ledger_file.read_text(encoding="utf-8")) if ledger_file.exists() else []
    previous = [x for x in ledger if x["label"] == label]
    if previous:
        if previous[-1].get("http") is None and previous[-1].get("error_type"):
            label += "_network_retry"
        else:
            raise RuntimeError("Duplicate request label refused; use a new evidence directory for another run")
    entry = {"label": label, "started_kst": now(), "authenticated": credential,
             "endpoint": re.sub(r"/[^/]+/(xml|json)/getStnPsgr/", r"/[REDACTED]/\1/getStnPsgr/", url),
             "params": {k: ("[REDACTED]" if k.lower() in ("apikey", "servicekey") else v) for k, v in (params or {}).items()}}
    started = time.monotonic()
    body = None
    try:
        result = SESSION.get(url, params=params, timeout=(8, 35), allow_redirects=False)
        body = result.content
        entry.update(http=result.status_code, bytes=len(body), sha256=hashlib.sha256(body).hexdigest(),
                     content_type=result.headers.get("Content-Type"), server_date=result.headers.get("Date"))
        # Response bodies only; request URLs and headers are never saved.
        if credential:
            safe = clean(body.decode("utf-8", errors="replace"))
            (OUT / (label + ".txt")).write_text(safe, encoding="utf-8")
        else:
            (OUT / (label + ".bin")).write_bytes(body)
    except requests.RequestException as error:
        # Do not serialize exception messages: they can include the credential URL.
        entry["error_type"] = type(error).__name__
    entry.update(finished_kst=now(), elapsed_ms=round((time.monotonic() - started) * 1000, 2))
    ledger.append(entry)
    save("requests.json", ledger)
    print(json.dumps({k: entry.get(k) for k in ("label", "http", "bytes", "elapsed_ms", "error_type")}), flush=True)
    return body, entry


def inventory():
    files = list(ROOT.glob(".env*")) + list((ROOT / "backend").glob(".env*")) + list((ROOT / "frontend").glob(".env*"))
    info = {str(p.relative_to(ROOT)): {k: bool(v and v.strip()) for k, v in dotenv_values(p).items()
                                      if any(x in k.upper() for x in ("KEY", "DB_", "DATABASE", "BASE_URL"))}
            for p in files if p.is_file()}
    tkeys = [k for k, v in ENV.items() if v and any(x in k.upper() for x in ("TDATA", "T_DATA", "T_DATA_SEOUL")) and "KEY" in k.upper()]
    missing_db = [k for k in ("DB_HOST", "DB_NAME", "DB_USER_PASSWORD") if not ENV.get(k)]
    info["availability"] = {"td_data_key_names": tkeys, "seoul_key": bool(ENV.get("SEOUL_OPEN_API_KEY")),
                            "data_go_kr_key": bool(ENV.get("DATA_GO_KR_SERVICE_KEY")), "missing_db_fields": missing_db,
                            "database_status": "NOT_CONNECTED_CONFIG_MISSING" if missing_db else "CONFIGURED_NOT_YET_READ"}
    save("inventory.json", info)
    print(json.dumps(info["availability"], ensure_ascii=False))
    # An explicitly configured application account only; transaction is read-only.
    if not missing_db:
        import psycopg
        try:
            with psycopg.connect(host=ENV["DB_HOST"], port=ENV.get("DB_PORT", "5432"), dbname=ENV["DB_NAME"],
                                 user=ENV.get("DB_USER_USERNAME", "noldaga_app"), password=ENV["DB_USER_PASSWORD"],
                                 connect_timeout=5, options="-c default_transaction_read_only=on -c statement_timeout=10000") as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT festival_id,name,latitude,longitude FROM festivals WHERE region_code='SEOUL' AND latitude IS NOT NULL AND longitude IS NOT NULL")
                    rows = [{"festival_id": r[0], "name": r[1], "lat": float(r[2]), "lng": float(r[3])} for r in cur.fetchall()]
                    save("database_festivals.json", {"at": now(), "rows": rows, "read_only": True})
        except Exception as error:
            save("database_status.json", {"status": "FAILED", "error_type": type(error).__name__})


def public():
    urls = {
        "crosswalk_historical_csv": "https://t-data.seoul.go.kr/dataprovide/download.do?id=11332",
        "bus_historical_csv": "https://t-data.seoul.go.kr/dataprovide/download.do?id=11339",
        "subway_master_page": "https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=36",
        "subway_spec": "https://data.seoul.go.kr/dataList/openApiView.do?infId=OA-22723&srvType=A",
    }
    for label, url in urls.items():
        request(label, url)


def subway():
    key = ENV.get("SEOUL_OPEN_API_KEY")
    if not key:
        save("subway_status.json", {"status": "HELD_KEY_MISSING"})
        return
    # Official Seoul gateway, same authentication system as OA-22723.
    day = datetime.now(KST).date()
    for offset in (0, 1, 2):
        date = (day - timedelta(days=offset)).strftime("%Y%m%d")
        request("subway_day_" + date, f"http://openapi.seoul.go.kr:8088/{key}/xml/getStnPsgr/1/10/{date}", credential=True)


def supplement():
    request("subway_master_csv", "https://t-data.seoul.go.kr/dataprovide/download.do?id=10229")
    key = ENV.get("SEOUL_OPEN_API_KEY")
    if key:
        date = (datetime.now(KST).date() - timedelta(days=1)).strftime("%Y%m%d")
        for code in ("0150", "150", "0152"):
            request("subway_station_" + code,
                    f"http://openapi.seoul.go.kr:8088/{key}/xml/getStnPsgr/1/1000/{date}/{code}", credential=True)


def hourcheck():
    from urllib.parse import quote
    key = ENV.get("SEOUL_OPEN_API_KEY")
    if not key:
        return
    date = (datetime.now(KST).date() - timedelta(days=1)).strftime("%Y%m%d")
    for code, name in (("0150", "서울역"), ("0152", "종각")):
        request("subway_hour08_" + code,
                f"http://openapi.seoul.go.kr:8088/{key}/xml/getStnPsgr/1/100/{date}/{code}/{quote(name)}/08", credential=True)


def mapstations():
    key = ENV.get("SEOUL_OPEN_API_KEY")
    if not key:
        return
    date = (datetime.now(KST).date() - timedelta(days=1)).strftime("%Y%m%d")
    for code in ("0151", "0425", "2534"):
        request("subway_station_" + code,
                f"http://openapi.seoul.go.kr:8088/{key}/xml/getStnPsgr/1/1000/{date}/{code}", credential=True)


def tdata():
    keys = [v for k, v in ENV.items() if v and any(x in k.upper() for x in ("TDATA", "T_DATA")) and "KEY" in k.upper()]
    if not keys and "--prompt-tdata" in __import__("sys").argv:
        supplied_key = getpass.getpass("T-DATA key (hidden, memory only): ").strip()
        if supplied_key:
            keys = [supplied_key]
            SECRETS.append(supplied_key)
    if not keys:
        save("tdata_status.json", {"status": "HELD_KEY_MISSING", "actual_calls": 0})
        print("T-DATA held: no configured key")
        return
    # Three samples per service, >10 seconds apart. No automatic retries.
    for round_no in range(3):
        for kind, service in (("bus", "v2xBusStationCrowdedInformation"), ("crosswalk", "v2xCrosswalkPedestrianInformation")):
            request(f"{kind}_live_{round_no + 1}", "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/" + service + "/1.0/",
                    params={"apiKey": keys[0], "type": "json", "pageNo": 2 if round_no == 1 else 1, "numOfRows": 100}, credential=True)
        if round_no < 2:
            time.sleep(30)
    save("tdata_status.json", {"status": "EXECUTED_WITH_MEMORY_ONLY_KEY", "actual_calls": 6,
                               "source": "hidden input", "key_persisted": False})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("inventory", "public", "subway", "tdata", "supplement", "hourcheck", "mapstations"))
    parser.add_argument("--prompt-tdata", action="store_true")
    globals()[parser.parse_args().phase]()
