# W69 DEMO-TC-03·08·12: 관리자 격리 시험 API로 혼잡 원본 장애 B1~B5를 차례로 주입하고 최종 결과를 DB와 대조한다.
# 사용: python3 -I w69_crowd.py <관리자 이메일> <결과 폴더>   (비밀번호는 환경변수 W128_PW)
import json, os, subprocess, sys, time, urllib.request
API = "http://127.0.0.1:18002/api/v1"
EM, OUT = sys.argv[1], sys.argv[2]
LIVE = os.path.join(OUT, "live.log")
SCN_ALL = [("B2", "500 한 번 뒤 재조회 정상 → 정상 복구 기대 (DEMO-TC-03)"),
       ("B5", "200이지만 관측 시각 75분 전 → 정상 복구로 기록하면 안 됨 (DEMO-TC-03 반대)"),
       ("B1", "원본 연결 실패 → 유효 캐시 기대 (DEMO-TC-08)"),
       ("B3", "원본 시간 초과 → 유효 캐시 기대 (DEMO-TC-08)"),
       ("B4", "원본 429 호출 제한 → 회로 차단 (참고)")]
SCN = [s for s in SCN_ALL if s[0] in ("B2", "B1")]
t0 = time.time()
def say(m):
    line = f"[{time.strftime('%H:%M:%S')} +{int(time.time()-t0):>4}s] {m}"
    print(line, flush=True); open(LIVE, "a").write(line + "\n")
def call(method, path, body=None, tok=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {tok}"} if tok else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
def sql(q):
    r = subprocess.run(["docker", "exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At"], input=q, capture_output=True, text=True)
    return r.stdout.strip()
def login():
    return call("POST", "/auth/login", {"email": EM, "password": os.environ["W128_PW"]})[1]["access_token"]
tok = login()
say("관리자 로그인 완료. 정상 시험 요청 시작(20초)")
call("POST", "/admin/operations/local-recovery-trial/traffic/start", tok=tok); time.sleep(20)
summary = []
for scn, desc in SCN:
    tok = login()
    say(f"===== {scn}: {desc}")
    st, res = call("POST", "/admin/operations/local-recovery-trial", {"scenario": scn, "duration_s": 120, "judge_mode": "rules"}, tok)
    if st != 202:
        say(f"  시작 실패 HTTP {st}: {json.dumps(res, ensure_ascii=False)[:300]}"); summary.append({"scenario": scn, "start_http": st, "body": res}); continue
    last = None; trial = res["trial"]
    for _ in range(80):
        time.sleep(5)
        trial = call("GET", "/admin/operations/local-recovery-trial", tok=tok)[1]["trial"] or trial
        cur = (trial["status"], trial.get("recovery_hold"), bool(trial.get("early_warning")), trial.get("incident_id") is not None, trial.get("release_reason"))
        if cur != last:
            say(f"  상태 {trial['status']} · 조짐 {'있음' if cur[2] else '-'} · 사건 {'생성' if cur[3] else '-'} · 보류 {cur[1] or '-'} · 해제 {cur[4] or '-'}")
            last = cur
        if trial.get("released_at") and trial["status"] not in ("running", "pending", "injecting"):
            break
    inc = trial.get("incident_id")
    rec = {"scenario": scn, "trial": {k: v for k, v in trial.items() if k != "series"}}
    if inc:
        time.sleep(3)
        rec["outcome"] = sql(f"select coalesce(json_agg(o),'[]') from (select final_mode, responder_type, ui_data_mode, mttr_s, offered_requests, verified_route_count from incident_outcomes where incident_id='{inc}') o;")
        rec["incident"] = sql(f"select row_to_json(i) from (select status, failure_domain, closed_at from incident_logs where incident_id='{inc}') i;")
        rec["attempts"] = sql(f"select coalesce(json_agg(a order by created_at),'[]') from (select action, validation_result, stop_reason, rollback_reason, created_at from recovery_attempts where incident_id='{inc}') a;")
        rec["plans"] = sql(f"select coalesce(json_agg(row_to_json(p)),'[]') from (select * from recovery_plans where incident_id='{inc}') p;")
        rec["events"] = sql(f"select coalesce(json_agg(e order by e.created_at),'[]') from (select * from incident_events where incident_id='{inc}') e;")
        o = json.loads(rec["outcome"]); a = json.loads(rec["attempts"])
        say(f"  사건 결과: final_mode={[x['final_mode'] for x in o] or '없음'} · 화면 데이터={[x['ui_data_mode'] for x in o]} · 복구 시도={[(x['action'], x['validation_result']) for x in a] or '없음'}")
    else:
        say("  사건이 만들어지지 않음")
    json.dump(rec, open(os.path.join(OUT, f"crowd_{scn}.json"), "w"), ensure_ascii=False, indent=1, default=str)
    summary.append(rec); time.sleep(10)
call("POST", "/admin/operations/local-recovery-trial/traffic/stop", tok=login())
json.dump(summary, open(os.path.join(OUT, "crowd_summary.json"), "w"), ensure_ascii=False, indent=1, default=str)
say("끝. 결과 crowd_summary.json")
