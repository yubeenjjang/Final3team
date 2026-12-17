"""W51 본 실행 집계(조치 복구* = 장애 끝나기 10초 안쪽에 R2를 켠 사건, 인과 불분명): runs/main_*.json → 회차별·군별 표(markdown)와 summary json."""
import json, glob, statistics, sys, os
from datetime import datetime
D = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "b1", "runs")
def t(s): return datetime.fromisoformat(s.replace('Z', '+00:00').replace(' ', 'T')).timestamp()
def L(r, k): return json.load(open(f"{D}/{r}.{k}.json"))
rows = []
for f in sorted(glob.glob(f"{D}/main_*.json")):
    r = os.path.basename(f)[:-5]
    if "." in r: continue
    try:
        m = json.load(open(f))["manifest"]; w = L(r, "route_query_metrics"); inc = L(r, "incident_logs")
        at = L(r, "recovery_attempts"); oc = {x["incident_id"]: x for x in L(r, "incident_outcomes")}
    except Exception:
        continue
    _, arm, sc, _, seed = r.split("_")[0], r.split("_")[1], r.split("_")[2], r.split("_")[3], r.split("_")[4]
    pl = m["phase_lengths_s"]; fs = t(m["started_at"]) + pl["baseline"]; fe = fs + pl["fault"]
    fw = [x for x in w if fs <= t(x["window_at"]) < fe]
    off = sum(x["offered_requests"] for x in fw); val = sum(x["valid_completed_count"] for x in fw)
    p = [x["p95_ms"] for x in fw if x["p95_ms"] is not None]
    zero = len(fw) - len(p); over = sum(1 for q in p if q > 3000)
    inc.sort(key=lambda x: x["detected_at"])
    kinds = []
    for i in inc:
        o = oc.get(i["incident_id"]); a = next((x for x in at if x["incident_id"] == i["incident_id"]), None)
        rk = ((a or {}).get("after_metrics") or {}).get("recovery_kind")
        if o is None: k = "열림"
        elif o["final_mode"] != "normal_recovered": k = "미복구"
        elif t(i["detected_at"]) >= fe or (rk and "post_fault" in rk) or (o.get("responder_type") == "none"): k = "자연 회복"
        elif a and fe - t(a["action_enabled_at"]) < 10: k = "조치 복구*"
        else: k = "조치 복구"
        kinds.append((k, o and o["mttr_s"]))
    a1 = min(at, key=lambda x: x["action_enabled_at"]) if at else None
    st = None
    if a1:
        s0 = t(a1["action_enabled_at"]) + 20; s1 = t(a1["action_disabled_at"]) if a1.get("action_disabled_at") else fe
        sw = [x for x in w if s0 <= t(x["window_at"]) < min(s1, fe)]
        so = sum(x["offered_requests"] for x in sw); sp = [x["p95_ms"] for x in sw if x["p95_ms"] is not None]
        st = (sum(x["valid_completed_count"] for x in sw) / so if so else None, statistics.median(sp) if sp else None, len(sw))
    rows.append(dict(run=r, arm=arm.upper(), sc="고유" if sc == "unique" else "반복", seed=seed,
        detect=round(t(inc[0]["detected_at"]) - fs) if inc else None,
        r2=round(t(a1["action_enabled_at"]) - fs) if a1 else None,
        valid=val / off, over=over, bad=over + zero, zero=zero, n=len(fw), p95=statistics.median(p) if p else None,
        stable=st, qmax=max((x["queue_depth_max"] or 0) for x in fw), rej=sum(x["rejections"] or 0 for x in fw),
        tmo=sum(x["timeouts"] or 0 for x in fw),
        rollback=";".join(sorted({f'{x["validation_result"]}/{x["stop_reason"] or x["rollback_reason"] or "-"}' for x in at})) or "–",
        kinds=kinds, incidents=len(inc), attempts=len(at)))
def f3(x): return "–" if x is None else f"{x:.3f}"
def ms(x): return "–" if x is None else f"{x/1000:.2f}초"
print("| 경로 | seed | 군 | 감지 | R2 적용 | 유효율 | p95>3초 | 완료 0 | 나쁜 창 | p95 중앙값 | R2 안정 구간 유효율 / p95 | 대기열 최대 | 거절 | 시간 초과 | 검증/종료 사유 | 사건 종료(MTTR) |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for x in sorted(rows, key=lambda x: (x["sc"] != "고유", x["seed"], x["arm"])):
    st = x["stable"]; sts = "–" if not st else f"{f3(st[0])} / {ms(st[1])} ({st[2]}창)"
    ks = ", ".join(f"{k}({m}초)" if m is not None else k for k, m in x["kinds"]) or "–"
    print(f'| {x["sc"]} | {x["seed"]} | {x["arm"]} | +{x["detect"]}초 | {"–" if x["r2"] is None else "+%d초" % x["r2"]} | {f3(x["valid"])} | {x["over"]}/{x["n"]} | {x["zero"]}/{x["n"]} | {x["bad"]}/{x["n"]} | {ms(x["p95"])} | {sts} | {x["qmax"] if x["arm"]=="B1" else "–"} | {x["rej"]} | {x["tmo"]} | {x["rollback"]} | {ks} |')
print()
print("| 경로 | 군 | 회차 | 유효율 | 나쁜 창 | 완료 0 창 | p95 중앙값 | 조치 복구 / 자연 회복 / 미복구 | MTTR(조치 복구만) |")
print("|---|---|---|---|---|---|---|---|---|")
def rng(v, fmt):
    v = [z for z in v if z is not None]
    return "–" if not v else f"{fmt(statistics.median(v))} ({fmt(min(v))}~{fmt(max(v))})"
for sc in ("고유", "반복"):
    for arm in ("B0", "B1"):
        g = [x for x in rows if x["sc"] == sc and x["arm"] == arm]
        if not g: continue
        ks = [k for x in g for k, _ in x["kinds"]]
        mt = [m for x in g for k, m in x["kinds"] if k.startswith("조치 복구")]
        cnt = f'{ks.count("조치 복구") + ks.count("조치 복구*")} / {ks.count("자연 회복")} / {ks.count("미복구")}' + (f' (열림 {ks.count("열림")})' if "열림" in ks else "")
        if arm == "B0": cnt = f'– / – / 감지만 {len(ks)}'
        print(f'| {sc} | {arm} | {len(g)} | {rng([x["valid"] for x in g], f3)} | {rng([x["bad"] for x in g], lambda z: str(round(z)))} /48 | {rng([x["zero"] for x in g], lambda z: str(round(z)))} | {rng([x["p95"] for x in g], ms)} | {cnt} | {rng(mt, lambda z: str(round(z))+"초")} |')
json.dump(rows, open(os.path.join(D, "main_summary.json"), "w"), ensure_ascii=False, indent=1, default=str)
