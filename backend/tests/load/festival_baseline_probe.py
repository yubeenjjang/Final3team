"""지도·검색·상세 응답 시간 측정기 (수용 테스트 설계서 8.3절, AT-15·RETURN-TC-11).

귀가 경로에 부하를 넣기 "전"과 "중"에 같은 방법으로 돌려 오류율과 30초 창별 p95를 비교한다.
표준 라이브러리만 쓴다. 외부 공급원(TMAP·카카오)은 부르지 않는다.

    python backend/tests/load/festival_baseline_probe.py --label before --out before.json
    python backend/tests/load/festival_baseline_probe.py --base http://127.0.0.1:8000/api/v1 --windows 3

- 기능마다 초당 --rps번(기본 5) 일정한 간격으로 요청을 보낸다. 응답을 기다리지 않고 다음 요청을 보낸다.
- 200이어도 내용이 틀리면 오류로 센다: 지도는 결과 있음, 검색은 결과가 모두 요청 지역, 상세는 요청한 ID.
- --seed가 같으면 같은 요청 순서가 나온다(전·중 비교용).
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

KINDS = ("map", "search", "detail")


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, round(p / 100 * len(ordered) + 0.5) - 1))]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    ap.add_argument("--rps", type=float, default=5, help="기능마다 초당 요청 수")
    ap.add_argument("--window", type=int, default=30, help="관측창 길이(초)")
    ap.add_argument("--windows", type=int, default=3, help="관측창 수")
    ap.add_argument("--timeout", type=float, default=10)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--label", default="baseline", help="환경·단계 이름(예: vm-before)")
    ap.add_argument("--out", help="결과 JSON 저장 경로")
    a = ap.parse_args()

    def get(path: str) -> tuple[int, dict]:
        with urllib.request.urlopen(a.base + path, timeout=a.timeout) as r:
            return r.status, json.loads(r.read())

    _, page = get("/festivals?page_size=100")
    items = page["items"]
    ids = [f["festival_id"] for f in items][:30]
    words = sorted({f["name"][:2] for f in items if f.get("name")})[:10]
    regions = sorted({f["region_code"] for f in items if f.get("region_code")})[:5]
    if not (ids and words and regions):
        raise SystemExit("축제 데이터가 없어 측정할 수 없습니다.")
    rng = random.Random(a.seed)

    def build(kind: str):
        if kind == "map":
            return f"/festivals?page_size=100&page={rng.randint(1, 3)}", lambda d: d["total"] > 0 and bool(d["items"])
        if kind == "search":
            q, rg = urllib.parse.quote(rng.choice(words)), rng.choice(regions)
            return f"/festivals?q={q}&region={rg}&page_size=20", lambda d: all(x["region_code"] == rg for x in d["items"])
        fid = rng.choice(ids)
        return f"/festivals/{urllib.parse.quote(fid)}", lambda d: d.get("festival_id") == fid

    results: list[tuple[str, int, float, str | None]] = []
    lock = threading.Lock()
    t0 = time.time()

    def run(kind: str, path: str, ok, sched: float) -> None:
        start, err = time.perf_counter(), None
        try:
            status, body = get(path)
            if status != 200 or not ok(body):
                err = "bad_response"
        except Exception as e:  # 시간 초과·연결 오류도 실패로 센다
            err = type(e).__name__
        with lock:
            results.append((kind, int((sched - t0) // a.window), (time.perf_counter() - start) * 1000, err))

    with ThreadPoolExecutor(max_workers=30) as ex:
        for i in range(int(a.rps * a.window * a.windows)):
            for k, kind in enumerate(KINDS):
                sched = t0 + i / a.rps + k / (len(KINDS) * a.rps)
                time.sleep(max(0.0, sched - time.time()))
                path, ok = build(kind)
                ex.submit(run, kind, path, ok, sched)

    summary = {}
    for kind in KINDS:
        rows = [r for r in results if r[0] == kind]
        windows = []
        for w in range(a.windows):
            lat = [r[2] for r in rows if r[1] == w]
            windows.append({"window": w, "n": len(lat), "errors": sum(1 for r in rows if r[1] == w and r[3]),
                            "p50_ms": round(percentile(lat, 50), 1), "p95_ms": round(percentile(lat, 95), 1)})
        summary[kind] = {"n": len(rows), "errors": sum(1 for r in rows if r[3]),
                         "error_rate": round(sum(1 for r in rows if r[3]) / len(rows), 4),
                         "p95_ms": round(percentile([r[2] for r in rows], 95), 1), "windows": windows}
    out = {"label": a.label, "festivals_total": page["total"], "rps_each": a.rps, "window_s": a.window,
           "seed": a.seed, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t0)), "results": summary}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    for kind in KINDS:
        s = summary[kind]
        print(f"{kind:7} n={s['n']} 오류율={s['error_rate']:.2%} p95={s['p95_ms']}ms "
              f"창별p95={[w['p95_ms'] for w in s['windows']]} 창별n={[w['n'] for w in s['windows']]}")


if __name__ == "__main__":
    main()
