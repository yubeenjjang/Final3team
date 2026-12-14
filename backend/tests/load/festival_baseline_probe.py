"""지도·검색·상세 응답 시간 측정기 (수용 테스트 설계서 8.3절, AT-15·RETURN-TC-11).

귀가 경로에 부하를 넣기 "전"과 "중"에 같은 방법으로 돌려 오류율과 30초 창별 p95를 비교한다.
표준 라이브러리만 쓴다. 외부 공급원(TMAP·카카오)은 부르지 않는다.

    python backend/tests/load/festival_baseline_probe.py --label before --out before.json
    python backend/tests/load/festival_baseline_probe.py --label during --out during.json --baseline before.json

- 기능마다 초당 --rps번(기본 5) 일정한 간격으로 요청을 보낸다. 응답을 기다리지 않고 다음 요청을 보낸다.
- 200이어도 내용이 틀리면 오류로 센다.
  지도: 결과가 있음. 상세: 요청한 ID.
  검색: 실제 축제의 지역 + 이름 일부로 만들어 결과가 반드시 있어야 하고,
        결과가 모두 그 지역이며 이름이나 장소명에 검색어가 들어 있어야 한다(API와 같은 규칙, 띄어쓰기 무시).
- --seed가 같으면 같은 요청 순서가 나온다(전·중 비교용).
- 이 측정기는 API 성능만 본다. 지도 마커·상세 필수 정보의 화면 확인은 설계서 8.3절에 따로 기록한다.

판정(부하 중 측정에 --baseline 부하전.json 을 주면 출력, 설계서 8.3절 팀 내부 수용 기준):
- 기능별 p95 기준 = min(상한, max(평상시 p95 × 2, 평상시 p95 + 200ms)), 상한은 지도 1,000ms·검색 500ms·상세 500ms
- 30초 창 3개 이상, 창마다 30건 이상이고 모든 창의 p95가 기준 이하
- 오류율 1% 이하이고 평상시 대비 증가 +1%p 이하
- 표본이 모자라면 "판정 보류"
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
P95_CAP_MS = {"map": 1000, "search": 500, "detail": 500}
MIN_WINDOWS, MIN_PER_WINDOW, MAX_ERROR_RATE, MAX_ERROR_INCREASE = 3, 30, 0.01, 0.01


def compact(text: str | None) -> str:
    return "".join((text or "").split()).casefold()


def matches(item: dict, q: str) -> bool:
    return compact(q) in compact(item.get("name")) or compact(q) in compact(item.get("venue_name"))


def judge(current: dict, baseline: dict) -> dict:
    verdicts = {}
    for kind in KINDS:
        cur, base = current[kind], baseline[kind]
        limit = min(P95_CAP_MS[kind], max(base["p95_ms"] * 2, base["p95_ms"] + 200))
        wins = cur["windows"]
        reasons = []
        if len(wins) < MIN_WINDOWS or any(w["n"] < MIN_PER_WINDOW for w in wins):
            verdicts[kind] = {"verdict": "판정 보류", "p95_limit_ms": round(limit, 1), "reasons": ["표본 부족"]}
            continue
        over = [w["window"] for w in wins if w["p95_ms"] > limit]
        if over:
            reasons.append(f"p95 기준 {limit:.0f}ms 초과 창 {over}")
        if cur["error_rate"] > MAX_ERROR_RATE:
            reasons.append(f"오류율 {cur['error_rate']:.2%} > 1%")
        if cur["error_rate"] - base["error_rate"] > MAX_ERROR_INCREASE:
            reasons.append("오류율 증가 > +1%p")
        verdicts[kind] = {"verdict": "실패" if reasons else "통과", "p95_limit_ms": round(limit, 1), "reasons": reasons}
    return verdicts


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
    ap.add_argument("--baseline", help="부하 전 결과 JSON. 주면 8.3절 기준으로 판정한다")
    a = ap.parse_args()

    def get(path: str) -> tuple[int, dict]:
        with urllib.request.urlopen(a.base + path, timeout=a.timeout) as r:
            return r.status, json.loads(r.read())

    _, page = get("/festivals?page_size=100")
    items = page["items"]
    ids = [f["festival_id"] for f in items][:30]
    # 검색 조합: 실제 축제의 지역 + 이름 가운데 두 글자(띄어쓰기 제외). 그 축제가 있으니 결과가 반드시 있다.
    searches = []
    for f in items:
        name = "".join((f.get("name") or "").split())
        if f.get("region_code") and len(name) >= 2:
            mid = len(name) // 2
            searches.append((name[mid - 1:mid + 1], f["region_code"]))
    searches = sorted(set(searches))[:30]
    if not (ids and searches):
        raise SystemExit("축제 데이터가 없어 측정할 수 없습니다.")
    rng = random.Random(a.seed)

    def build(kind: str):
        if kind == "map":
            return f"/festivals?page_size=100&page={rng.randint(1, 3)}", lambda d: d["total"] > 0 and bool(d["items"])
        if kind == "search":
            q, rg = rng.choice(searches)
            return (f"/festivals?q={urllib.parse.quote(q)}&region={rg}&page_size=20",
                    lambda d: bool(d["items"]) and all(x["region_code"] == rg and matches(x, q) for x in d["items"]))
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
    if a.baseline:
        with open(a.baseline, encoding="utf-8") as f:
            base = json.load(f)
        if (base.get("seed"), base.get("rps_each"), base.get("window_s")) != (a.seed, a.rps, a.window):
            print("주의: 부하 전 측정과 seed·rps·창 길이가 달라 비교가 공정하지 않습니다.")
        out["baseline_label"] = base.get("label")
        out["judgement"] = judge(summary, base["results"])
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    for kind in KINDS:
        s = summary[kind]
        print(f"{kind:7} n={s['n']} 오류율={s['error_rate']:.2%} p95={s['p95_ms']}ms "
              f"창별p95={[w['p95_ms'] for w in s['windows']]} 창별n={[w['n'] for w in s['windows']]}")
    for kind, v in out.get("judgement", {}).items():
        print(f"판정 {kind:7} {v['verdict']} (p95 기준 {v['p95_limit_ms']}ms) {' / '.join(v['reasons'])}")


if __name__ == "__main__":
    main()
