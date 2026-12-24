"""W70 S6 MA-04: 시연 4종(규칙 판단, 모의 공급원)을 격리 API(18012)에서 차례로 실행. 외부·AI 호출 없음."""
import json, os, sys, time, urllib.request, urllib.error
A="http://127.0.0.1:18012/api/v1"; OUT=os.path.expanduser("~/tmp/w70/runs/lab"); os.makedirs(OUT, exist_ok=True)
def call(m,p,b=None,t=None):
    h={"Content-Type":"application/json"}; 
    if t: h["Authorization"]="Bearer "+t
    r=urllib.request.Request(A+p,method=m,data=json.dumps(b).encode() if b is not None else None,headers=h)
    try:
        with urllib.request.urlopen(r,timeout=30) as x: return x.status,json.load(x)
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read() or b"null")
s,l=call("POST","/auth/login",{"email":"w128-com10o-mxwol44w@example.test","password":os.environ["W128_PW"]}); tok=l["access_token"]
print("일반 확인", call("GET","/admin/operations/local-recovery-trial",t=tok)[1].get("available"), flush=True)
print("비로그인", call("POST","/admin/operations/local-recovery-trial",{"scenario":"DEMO_B1"})[0], flush=True)
for sc in ["DEMO_B1","DEMO_B2","DEMO_C1","DEMO_C2"]:
    t0=time.time(); s,b=call("POST","/admin/operations/local-recovery-trial",{"scenario":sc,"judge_mode":"rules","skip_warning":True},tok)
    if s!=202: print(sc,"시작 실패",s,b,flush=True); continue
    tid=b["trial"]["trial_id"]
    while time.time()-t0<200:
        time.sleep(3); s,g=call("GET","/admin/operations/local-recovery-trial",t=tok); tr=g.get("trial") or {}
        if tr.get("trial_id")==tid and tr.get("status") not in ("running","pending","starting","queued"): break
    inc=tr.get("incident_id"); s2,d=call("GET",f"/admin/incidents/{inc}",t=tok) if inc else (None,None)
    json.dump({"trial":tr,"incident":d},open(f"{OUT}/{sc}.json","w"),ensure_ascii=False,indent=1)
    print(sc,f"{time.time()-t0:.0f}초",tr.get("status"),tr.get("release_reason"),inc,"사건조회",s2,"상태",(d or {}).get("status"),"결과",(d or {}).get("outcome") or (d or {}).get("final_outcome"),flush=True)
print("완료")
