#!/usr/bin/env python3
"""서울시 실시간 도로 소통 API(TOPIS) 실호출 검증 도구.

확인하는 것
1. LinkWithLoad: 도로 축 코드로 링크 ID 목록을 받을 수 있는가 (OA-13309)
2. TrafficInfo: 링크별 실시간 속도·통행시간이 오는가 (OA-13291)
3. LinkInfo: 링크의 도로명·시작/종료 노드·거리가 오는가 (OA-13310)
4. LinkVerInfo: 링크 형상 좌표(GRS80 TM)가 오고, WGS84로 바꾸면 서울 안에 들어오는가 (OA-13311)
5. 같은 키(서울 열린데이터광장 일반 인증키)로 네 서비스가 모두 되는가, 링크 1개당 몇 번 호출이 필요한가

사용법
    export SEOUL_OPEN_API_KEY=...   # 없으면 화면에서 입력받는다(화면에 표시하지 않음)
    python3 topis_traffic_check.py                     # 기본: 도로 축 204의 앞 링크 3개
    python3 topis_traffic_check.py --axis 204 --links 5
    python3 topis_traffic_check.py --link-id 1220003800

- Python 3 표준 라이브러리만 쓴다.
- 키는 메모리에서만 쓰고, 저장하는 결과·출력에는 {KEY}로 바꿔 넣는다.
- 호출 수: 링크 목록 1회 + 링크마다 3회(소통·정보·Vertex). 기본값이면 총 10회.
"""

from __future__ import annotations

import argparse
import getpass
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "http://openapi.seoul.go.kr:8088"
KST = timezone(timedelta(hours=9))
OUT_DIR = Path(os.environ.get("NOLDAGA_OUT", Path(__file__).resolve().parent / "결과"))
TIMEOUT_S = 5.0

# 서울시 교통정보과 소통 색상 기준(km/h): (정체 이하, 서행 이하) — 초과하면 원활
SPEED_RULES = {
    "arterial": (15.0, 25.0),        # 간선도로
    "urban_expressway": (30.0, 50.0),  # 도시고속도로
}

# 서울 대략 범위(WGS84). 좌표계 판별용.
SEOUL_BOX = (37.40, 37.72, 126.75, 127.20)


# ---------------------------------------------------------------- 호출

def call(key: str, service: str, start: int, end: int, *params: str) -> dict:
    """서비스 하나를 호출하고 결과를 dict로 돌려준다. 키는 결과에 남기지 않는다."""
    path = "/".join([urllib.parse.quote(key, safe=""), "xml", service, str(start), str(end),
                     *(urllib.parse.quote(p, safe="") for p in params)])
    url = f"{BASE}/{path}/"
    masked = url.replace(urllib.parse.quote(key, safe=""), "{KEY}")
    began = time.monotonic()
    record: dict = {"service": service, "url": masked, "params": list(params)}
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as resp:
            body = resp.read()
            record["http"] = resp.status
    except urllib.error.HTTPError as exc:
        record.update(http=exc.code, error=f"HTTPError {exc.code}")
        body = b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        record.update(http=None, error=f"{type(exc).__name__}: {exc}".replace(key, "{KEY}"))
        body = b""
    record["elapsed_ms"] = round((time.monotonic() - began) * 1000)
    record["called_at"] = datetime.now(KST).isoformat(timespec="seconds")
    if body:
        record.update(parse(body))
    return record


def parse(body: bytes) -> dict:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return {"error": "XML 해석 실패", "raw_head": body[:200].decode("utf-8", "replace")}
    # 정상: <Service><list_total_count/><RESULT><CODE/>...<row/>...  오류: <RESULT><CODE/><MESSAGE/>
    result = root.find("RESULT") if root.tag != "RESULT" else root
    code = result.findtext("CODE") if result is not None else None
    message = result.findtext("MESSAGE") if result is not None else None
    rows = [{child.tag.lower(): (child.text or "").strip() for child in row} for row in root.findall("row")]
    return {"code": code, "message": message, "total": root.findtext("list_total_count"), "rows": rows}


# ---------------------------------------------------------------- 좌표 변환 (GRS80 TM → WGS84)

_A = 6378137.0
_F = 1 / 298.257222101
_E2 = _F * (2 - _F)
_EP2 = _E2 / (1 - _E2)

# 후보 좌표계: (이름, 원점 위도, 중앙 경선, 가산 동, 가산 북)
TM_CANDIDATES = [
    ("EPSG:5186 중부원점(FN 600000)", 38.0, 127.0, 200000.0, 600000.0),
    ("EPSG:5181 중부원점(FN 500000)", 38.0, 127.0, 200000.0, 500000.0),
]


def _meridian_arc(phi: float) -> float:
    e2, e4, e6 = _E2, _E2 ** 2, _E2 ** 3
    return _A * ((1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
                 - (3 * e2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * math.sin(2 * phi)
                 + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * phi)
                 - (35 * e6 / 3072) * math.sin(6 * phi))


def tm_to_wgs84(x: float, y: float, lat0: float, lon0: float, fe: float, fn: float) -> tuple[float, float]:
    """Transverse Mercator 역변환(Snyder). GRS80과 WGS84 차이는 무시할 만큼 작다."""
    m = _meridian_arc(math.radians(lat0)) + (y - fn)
    mu = m / (_A * (1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - _E2)) / (1 + math.sqrt(1 - _E2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
            + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu)
            + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    sin1, cos1, tan1 = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    c1 = _EP2 * cos1 ** 2
    t1 = tan1 ** 2
    n1 = _A / math.sqrt(1 - _E2 * sin1 ** 2)
    r1 = _A * (1 - _E2) / (1 - _E2 * sin1 ** 2) ** 1.5
    d = (x - fe) / n1
    lat = phi1 - (n1 * tan1 / r1) * (d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * _EP2) * d ** 4 / 24
                                     + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * _EP2 - 3 * c1 ** 2) * d ** 6 / 720)
    lon = math.radians(lon0) + (d - (1 + 2 * t1 + c1) * d ** 3 / 6
                                + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * _EP2 + 24 * t1 ** 2) * d ** 5 / 120) / cos1
    return math.degrees(lat), math.degrees(lon)


def in_seoul(lat: float, lng: float) -> bool:
    return SEOUL_BOX[0] <= lat <= SEOUL_BOX[1] and SEOUL_BOX[2] <= lng <= SEOUL_BOX[3]


def convert_vertices(rows: list[dict]) -> dict:
    """Vertex 행을 순서대로 정렬하고, 서울 안에 들어오는 좌표계를 골라 WGS84로 바꾼다."""
    pts = []
    for row in rows:
        try:
            pts.append((int(row.get("ver_seq", 0)), float(row["grs80tm_x"]), float(row["grs80tm_y"])))
        except (KeyError, ValueError):
            continue
    pts.sort()
    if not pts:
        return {"crs": None, "points": [], "note": "Vertex 좌표 없음"}
    for name, *params in TM_CANDIDATES:
        converted = [tm_to_wgs84(x, y, *params) for _, x, y in pts]
        if all(in_seoul(lat, lng) for lat, lng in converted):
            return {"crs": name, "count": len(converted),
                    "points": [[round(lat, 6), round(lng, 6)] for lat, lng in converted]}
    return {"crs": None, "count": len(pts), "points": [],
            "note": "후보 좌표계로 바꾼 결과가 서울 범위 밖 — 좌표계 확인 필요",
            "raw_first": [pts[0][1], pts[0][2]]}


# ---------------------------------------------------------------- 등급

def speed_grade(speed: float, road_class: str) -> str:
    jam, slow = SPEED_RULES[road_class]
    if speed <= jam:
        return "정체"
    if speed <= slow:
        return "서행"
    return "원활"


# ---------------------------------------------------------------- 실행

def main() -> int:
    ap = argparse.ArgumentParser(description="서울시 실시간 도로 소통 API 실호출 검증")
    ap.add_argument("--axis", default="204", help="도로 축 코드(기본 204: 열린데이터광장 예시 값)")
    ap.add_argument("--links", type=int, default=3, help="검증할 링크 수(기본 3)")
    ap.add_argument("--link-id", action="append", default=[], help="링크 ID를 직접 지정(여러 번 가능). 지정하면 --axis 조회 생략")
    args = ap.parse_args()

    key = os.environ.get("SEOUL_OPEN_API_KEY") or getpass.getpass("서울 열린데이터광장 인증키(화면에 표시되지 않음): ")
    key = key.strip()
    if not key:
        print("인증키가 없습니다.", file=sys.stderr)
        return 2

    report: dict = {
        "tool": "topis_traffic_check.py",
        "run_at": datetime.now(KST).isoformat(timespec="seconds"),
        "note": "키는 {KEY}로 바꿔 저장. 도로 소통 정보는 공공누리 1유형(출처: 서울특별시 TOPIS).",
        "calls": [],
        "links": [],
    }

    if args.link_id:
        link_ids = args.link_id
    else:
        listing = call(key, "LinkWithLoad", 1, max(args.links, 1) * 2, args.axis)
        report["calls"].append(listing)
        link_ids = [row["link_id"] for row in listing.get("rows", []) if row.get("link_id")][: args.links]
        if not link_ids:
            print(f"[실패] LinkWithLoad(axis={args.axis}) 결과 없음: {listing.get('code')} {listing.get('message') or listing.get('error')}")

    for link_id in link_ids:
        traffic = call(key, "TrafficInfo", 1, 5, link_id)
        info = call(key, "LinkInfo", 1, 5, link_id)
        vertex = call(key, "LinkVerInfo", 1, 1000, link_id)
        report["calls"] += [traffic, info, vertex]

        t_row = (traffic.get("rows") or [{}])[0]
        i_row = (info.get("rows") or [{}])[0]
        link: dict = {
            "link_id": link_id,
            "road_name": i_row.get("road_name"),
            "start_node": i_row.get("st_node_nm"),
            "end_node": i_row.get("ed_node_nm"),
            "map_dist": i_row.get("map_dist"),
            "speed_kmh": t_row.get("prcs_spd"),
            "travel_time_s": t_row.get("prcs_trv_time"),
            "geometry": convert_vertices(vertex.get("rows") or []),
        }
        try:
            speed = float(link["speed_kmh"])
            # 응답에 도로 종류가 없어 두 기준을 모두 적는다. 실제 적용은 도로 분류 정보로 결정해야 한다.
            link["grade_if_arterial"] = speed_grade(speed, "arterial")
            link["grade_if_urban_expressway"] = speed_grade(speed, "urban_expressway")
        except (TypeError, ValueError):
            link["grade_if_arterial"] = link["grade_if_urban_expressway"] = None
        report["links"].append(link)

    # 요약
    services = {}
    for c in report["calls"]:
        s = services.setdefault(c["service"], {"calls": 0, "ok": 0, "codes": set(), "ms": []})
        s["calls"] += 1
        s["ok"] += c.get("code") == "INFO-000"
        s["codes"].add(c.get("code") or c.get("error") or "응답 없음")
        s["ms"].append(c["elapsed_ms"])
    report["summary"] = {
        name: {"calls": v["calls"], "ok": v["ok"], "codes": sorted(v["codes"]),
               "max_ms": max(v["ms"]), "avg_ms": round(sum(v["ms"]) / len(v["ms"]))}
        for name, v in services.items()
    }
    report["summary_total_calls"] = len(report["calls"])

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{datetime.now(KST):%Y-%m-%d_%H%M}_topis-traffic.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if key in text:  # 혹시라도 키가 섞이면 저장하지 않는다
        print("[중단] 결과에 키가 포함되어 저장하지 않았습니다.", file=sys.stderr)
        return 3
    out.write_text(text, encoding="utf-8")

    print(f"총 호출 {len(report['calls'])}회")
    for name, s in report["summary"].items():
        print(f"  {name:13s} 성공 {s['ok']}/{s['calls']}  코드 {', '.join(s['codes'])}  평균 {s['avg_ms']}ms")
    for link in report["links"]:
        geo = link["geometry"]
        print(f"  링크 {link['link_id']} {link['road_name'] or '-'} ({link['start_node'] or '-'}→{link['end_node'] or '-'}) "
              f"속도 {link['speed_kmh'] or '-'}km/h, 간선 기준 {link['grade_if_arterial'] or '-'}, "
              f"도시고속 기준 {link['grade_if_urban_expressway'] or '-'}, 좌표 {geo.get('count', 0)}점 {geo.get('crs') or geo.get('note', '')}")
    print(f"결과 저장: {out}")
    ok = all(s["ok"] == s["calls"] for s in report["summary"].values()) and report["links"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
