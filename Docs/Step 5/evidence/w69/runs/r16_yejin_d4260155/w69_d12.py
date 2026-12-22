import json, os, sys, urllib.request
from datetime import datetime, timedelta, timezone
API="http://127.0.0.1:18002/api/v1"; mode=sys.argv[1]
def call(m,p,b=None,t=None):
    h={"Content-Type":"application/json"}; h.update({"Authorization":f"Bearer {t}"} if t else {})
    r=urllib.request.Request(API+p,method=m,data=json.dumps(b).encode() if b is not None else None,headers=h)
    try:
        with urllib.request.urlopen(r,timeout=30) as x: return x.status, json.load(x)
    except urllib.error.HTTPError as e: return e.code, None
tok=lambda em: call("POST","/auth/login",{"email":em,"password":os.environ["W128_PW"]})[1]["access_token"]
adm=tok("w128-com10o-mxwol44w@example.test")
KST=timezone(timedelta(hours=9)); now=datetime.now(KST).replace(microsecond=0)
if mode=="create":
    s,b=call("POST","/admin/notices",{"festival_id":"fst_01M835B57450M888RBNEFVRWWA","type":"operation","title":"W69-D12 재확인 공지","content":"출처·원문 게시 시각 표시 확인용","source_url":"https://example.org/w69-d12","effective_from":(now-timedelta(hours=1)).isoformat(),"effective_to":(now+timedelta(days=1)).isoformat(),"source_published_at":(now-timedelta(hours=2)).isoformat()},adm)
    n=b["notice_id"]; call("POST",f"/admin/notices/{n}/review",{"decision":"approve"},adm); print(n, (now-timedelta(hours=2)).strftime("%m.%d %H:%M"))
else:
    print(call("POST",f"/admin/notices/{mode}/end",{"reason":"W69 D12 확인 정리"},adm)[0])
