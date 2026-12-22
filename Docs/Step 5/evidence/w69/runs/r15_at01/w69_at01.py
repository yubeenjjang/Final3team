"""W69 AT-01: 공지 공개 표시·수동 관리·승인 뒤 경로 통제 반영을 시험 묶음 API(main c80e4b06)에서 확인. 외부 호출 0회."""
import json, os, subprocess, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
API = "http://127.0.0.1:18002/api/v1"; OUT, LOG = sys.argv[1], sys.argv[2]
ADMIN_EM, OP_EM, USER_EM = "w128-com10o-mxwol44w@example.test", "w128-com10o-mxwoj32n@example.test", "w128-rec01@example.test"
F1, F2 = "fst_01M835B57450M888RBNEFVRWWA", "fst_01M835BMB1QD1DFYQEN3GR8FVK"
KST = timezone(timedelta(hours=9)); now = datetime.now(KST).replace(microsecond=0)
iso = lambda d: d.isoformat()
res, checks, created = {}, [], []
def say(m):
    l = f"[{datetime.now():%H:%M:%S}] {m}"; print(l); open(LOG, "a").write(l + "\n")
def call(method, path, body=None, tok=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if tok: h["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try: return e.code, json.load(e)
        except Exception: return e.code, None
def login(em): return call("POST", "/auth/login", {"email": em, "password": os.environ["W128_PW"]})[1]["access_token"]
def check(name, ok, detail=""):
    checks.append({"check": name, "ok": bool(ok), "detail": detail}); say(f"  {'통과' if ok else '실패'} | {name} {detail}")
def public(fid, **q):
    qs = "&".join(f"{k}={v}" for k, v in q.items()); s, b = call("GET", f"/festivals/{fid}/notices" + (f"?{qs}" if qs else "")); return b
def ids(b): return [i["notice_id"] for i in (b or {}).get("items", [])]
def sql(q):
    r = subprocess.run(["docker", "exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At"], input=q, capture_output=True, text=True)
    return r.stdout.strip()
adm, op, usr = login(ADMIN_EM), login(OP_EM), login(USER_EM)
tag = f"W69-AT01 {now:%H%M%S}"
base = {"type": "operation", "content": f"{tag} 시험 공지 본문", "source_url": "https://example.org/w69-at01",
        "effective_from": iso(now - timedelta(hours=1)), "effective_to": iso(now + timedelta(days=2)),
        "source_published_at": iso(now - timedelta(hours=2))}
say(f"===== ① 수동 관리 (FR-O06) — 운영자 {OP_EM.split('@')[0]}, 관리자, 일반 회원")
s, b = call("POST", "/admin/notices", {**base, "festival_id": F1, "title": f"{tag} 운영 공지"}, op); n1 = (b or {}).get("notice_id"); created.append(n1)
check("운영자 등록 → 201 pending", s == 201 and b.get("approval_status") == "pending", f"{s} {b and b.get('approval_status')}")
check("승인 전 공개 목록에 없음", n1 not in ids(public(F1)))
s, b = call("POST", "/admin/notices", {**base, "festival_id": F1, "title": f"{tag} 회원 등록 시도"}, usr)
check("일반 회원 등록 → 403", s == 403, str(s))
s, b = call("PATCH", f"/admin/notices/{n1}", {"content": f"{tag} 수정한 본문"}, op)
check("운영자 수정 → 200", s == 200, f"{s} {b and b.get('approval_status')}")
s, b = call("PATCH", f"/admin/notices/{n1}", {"content": "회원 수정 시도"}, usr)
check("일반 회원 수정 → 403", s == 403, str(s))
s, b = call("POST", f"/admin/notices/{n1}/review", {"decision": "approve"}, usr)
check("일반 회원 승인 → 403", s == 403, str(s))
s, b = call("POST", f"/admin/notices/{n1}/review", {"decision": "approve"}, adm)
check("관리자 승인 → approved", s == 200 and b.get("approval_status") == "approved", f"{s} {b}")
pb = public(F1); item = next((i for i in pb.get("items", []) if i["notice_id"] == n1), None)
check("승인 뒤 공개 목록에 표시", item is not None)
if item:
    check("원문·출처·게시/효력 시각이 응답에 있음", item.get("content") == f"{tag} 수정한 본문" and item.get("source_url") and item.get("source_published_at") and item.get("effective_from") and item.get("effective_to"),
          json.dumps({k: item.get(k) for k in ("content", "source_url", "source_published_at", "effective_from", "effective_to")}, ensure_ascii=False))
s, b = call("PATCH", f"/admin/notices/{n1}", {"title": f"{tag} 운영 공지(재수정)"}, op)
check("승인된 공지 재수정 → pending", s == 200 and b.get("approval_status") == "pending", f"{s} {b and b.get('approval_status')}")
check("재수정 뒤 공개 목록에서 빠짐", n1 not in ids(public(F1)))
call("POST", f"/admin/notices/{n1}/review", {"decision": "approve"}, adm)
ev = sql(f"select action||'|'||coalesce(actor,'')||'|'||(before_value is not null)::text||'|'||(after_value is not null)::text||'|'||to_char(created_at,'HH24:MI:SS') from notice_events where notice_id='{n1}' order by created_at, event_id;")
res["notice_events_n1"] = ev.splitlines()
check("notice_events에 등록·수정·승인·재수정 이력(변경 전후 값·시각)", len(ev.splitlines()) >= 5, " / ".join(l.split("|")[0] + ("(전후값)" if l.split("|")[2:4] == ["true", "true"] else "") for l in ev.splitlines()))
say("===== ② 공개 표시 (FR-F05) — 종료 공지·다른 축제 공지·교통 통제 구분")
s, b = call("POST", "/admin/notices", {**base, "festival_id": F1, "title": f"{tag} 이미 끝난 공지", "effective_from": iso(now - timedelta(days=3)), "effective_to": iso(now - timedelta(days=1)), "source_published_at": iso(now - timedelta(days=3))}, op)
n_end = b.get("notice_id"); created.append(n_end); call("POST", f"/admin/notices/{n_end}/review", {"decision": "approve"}, adm)
s, b = call("POST", "/admin/notices", {**base, "festival_id": F2, "title": f"{tag} 다른 축제 공지"}, op)
n_other = b.get("notice_id"); created.append(n_other); call("POST", f"/admin/notices/{n_other}/review", {"decision": "approve"}, adm)
road = [{"kind": "road_segment", "name": "W69 시험 도로 구간", "lat": 37.5692, "lng": 126.9776}]
s, b = call("POST", "/admin/notices", {**base, "type": "traffic_control", "festival_id": F1, "title": f"{tag} 교통 통제", "targets": road}, op)
n_tc = b.get("notice_id"); created.append(n_tc)
s, b = call("POST", f"/admin/notices/{n_tc}/review", {"decision": "approve"}, adm)
pb = public(F1); got = ids(pb)
check("효력 종료 공지는 현재 목록에 없음", n_end not in got)
check("다른 축제 공지가 섞이지 않음", n_other not in got)
check("다른 축제 공지는 그 축제에만 표시", n_other in ids(public(F2)))
types = {i["notice_id"]: i["type"] for i in pb.get("items", [])}
check("운영 공지와 교통 통제가 type으로 구분", types.get(n1) == "operation" and types.get(n_tc) == "traffic_control", json.dumps({k: types.get(k) for k in (n1, n_tc)}))
allb = public(F1, active_only="false"); endi = next((i for i in allb.get("items", []) if i["notice_id"] == n_end), None)
check("active_only=false에서도 종료 공지는 효력 종료 시각이 과거로 나옴", endi is None or endi.get("effective_to", "") < iso(datetime.now(KST)), json.dumps(endi and {k: endi.get(k) for k in ("effective_to", "status")}, ensure_ascii=False))
res["public_F1"] = pb
say("===== ③ 승인 흐름과 경로 통제 (FR-D05 같은 승인 흐름을 수동 통제 공지로 확인, 모의 경로)")
body = {"request_id": f"w69-at01-{now:%H%M%S}", "festival_id": F1, "destination": {"lat": 37.5665, "lng": 126.978}}
s, ready = call("POST", "/routes/return", body, usr, {"X-Mock-Scenario": "sync_ready"})
say(f"  경로 요청: {s} {ready and ready.get('route_status')}")
s, b = call("POST", "/admin/notices", {**base, "type": "road_closure", "festival_id": F1, "title": f"{tag} 통제 승인 대기", "targets": road}, op)
n_pend = b.get("notice_id"); created.append(n_pend)
s, rp = call("POST", "/routes/return", body, usr, {"X-Mock-Scenario": "sync_ready"})
check("통제 공지 승인 대기 중엔 같은 경로 요청 그대로(통제 변경 없음)", rp and rp.get("route_request_id") == ready.get("route_request_id") and not (rp.get("error") or {}).get("code") == "ROUTE_CONTROL_CHANGED", json.dumps((rp or {}).get("error"), ensure_ascii=False))
s, b = call("POST", f"/admin/notices/{n_pend}/review", {"decision": "reject", "reason": "W69 반려 시험"}, adm)
check("반려 → rejected, 공개 목록 없음", b.get("approval_status") == "rejected" and n_pend not in ids(public(F1)), str(b))
s, rp = call("POST", "/routes/return", body, usr, {"X-Mock-Scenario": "sync_ready"})
check("반려 뒤에도 경로 통제 변경 없음", not ((rp or {}).get("error") or {}).get("code") == "ROUTE_CONTROL_CHANGED", json.dumps((rp or {}).get("error"), ensure_ascii=False))
s, b = call("POST", "/admin/notices", {**base, "type": "road_closure", "festival_id": F1, "title": f"{tag} 통제 승인", "targets": road}, op)
n_ok = b.get("notice_id"); created.append(n_ok)
s, b = call("POST", f"/admin/notices/{n_ok}/review", {"decision": "approve"}, adm)
check("승인 → 통제 버전 반환", b.get("approval_status") == "approved" and b.get("control_version"), str(b))
time.sleep(11)
s, rp = call("POST", "/routes/return", body, usr, {"X-Mock-Scenario": "sync_ready"})
check("승인 뒤 같은 경로 재요청 → ROUTE_CONTROL_CHANGED", ((rp or {}).get("error") or {}).get("code") == "ROUTE_CONTROL_CHANGED", f"{s} {json.dumps((rp or {}).get('error'), ensure_ascii=False)}")
s, fr = call("POST", "/routes/return", {**body, "request_id": body["request_id"] + "-fresh"}, usr, {"X-Mock-Scenario": "sync_ready"})
check("새 경로 요청에 승인된 통제 공지 안내 포함", any(f"{tag} 통제 승인" in n for n in (fr or {}).get("notices", [])), json.dumps({"status": (fr or {}).get("route_status"), "verification": (fr or {}).get("verification_status"), "notices": (fr or {}).get("notices", [])[:2]}, ensure_ascii=False))
ev = sql(f"select action||'|'||coalesce(reason,'') from notice_events where notice_id in ('{n_pend}','{n_ok}') order by created_at;")
check("승인·반려 이력(반려 사유 포함)", "reject|W69 반려 시험" in ev and "approve|" in ev, ev.replace("\n", " / "))
res["checks"] = checks; res["created"] = created
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
say(f"합계: 통과 {sum(c['ok'] for c in checks)} / {len(checks)}  (만든 공지 {len(created)}개: {' '.join(created)})")
