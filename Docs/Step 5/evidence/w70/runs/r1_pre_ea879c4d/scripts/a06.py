"""W70 S3 A06-TC-04~08 일부: 실제 API→Redis→워커(AI 키 없음)에서 목적지 원문 잔류·소유권·중복 요청 확인."""
import json,os,subprocess,time,urllib.request,urllib.error,uuid
A="http://127.0.0.1:18012/api/v1"; F="fst_01M835B57450M888RBNEFVRWWA"; M="둘리칠공"; R=[]; PW=os.environ["W128_PW"]
def sh(*c,i=None): r=subprocess.run(c,input=i,capture_output=True,text=True); return (r.stdout+r.stderr).strip()
def redis(*a): return sh("docker","exec","nolw128-redis","redis-cli",*a)
def sql(q): return sh("docker","exec","-i","nolw128-db","psql","-U","postgres","-d","noldaga","-At",i=q)
def call(m,p,b=None,t=None,h=None):
    H={"Content-Type":"application/json",**(h or {})}
    if t: H["Authorization"]="Bearer "+t
    try:
        with urllib.request.urlopen(urllib.request.Request(A+p,method=m,data=json.dumps(b).encode() if b is not None else None,headers=H),timeout=30) as x:
            d=x.read(); return x.status,json.loads(d) if d else None,x.headers
    except urllib.error.HTTPError as e: d=e.read(); return e.code,json.loads(d) if d else None,e.headers
def ck(n,ok,d=""): R.append((n,bool(ok),str(d))); print("통과" if ok else "실패","|",n,"|",str(d)[:260],flush=True)
def user(tag):
    em=f"w70-a06{tag}-{uuid.uuid4().hex[:8]}@example.test"
    call("POST","/auth/signup",{"email":em,"password":PW,"display_name":f"a06{tag}{uuid.uuid4().hex[:5]}","birth_year":1995,"gender":"female"})
    return em,call("POST","/auth/login",{"email":em,"password":PW})[1]["access_token"]
def ask(msg,t=None,dest=None,cv=None,rid=None):
    b={"request_id":rid or uuid.uuid4().hex,"message":msg,"context":{"festival_id":F}}
    if dest: b["context"]["destination"]={"type":"place","query":dest}
    if cv: b["conversation_id"]=cv
    return call("POST","/assistant/query",b,t)
def key(r): return redis("EXISTS","assistant:destination:"+r)
def allredis():
    ks=[k for k in redis("--scan").splitlines() if k]; return [k for k in ks if M in k or M in redis("GET",k)]
def wait(run,t,tok):
    for _ in range(25):
        s,b,_h=call("GET",f"/assistant/runs/{run}",t=t,h={"X-Run-Access-Token":tok} if tok else None)
        if s!=200 or b.get("run_status") in("succeeded","failed","completed","cancelled"): return s,b
        time.sleep(1)
    return s,b
sub=sql("select count(*) from assistant_runs"); (ea,ta),(eb,tb),(ew,tw)=user("a"),user("b"),user("w")
sh("docker","pause","nolw128-agent-worker")
try:
    rid=uuid.uuid4().hex; s,b1,_=ask("집에 가는 길 알려줘",ta,M+"아파트",rid=rid); r1=b1.get("run_id"); print(s,{k:(v if 'token' not in k else '<가림>') for k,v in b1.items()})
    ck("접수 202, 대기 중 목적지는 Redis에만 있음",s==202 and key(r1)=="1",f"TTL {redis('TTL','assistant:destination:'+r1)}초")
    s,b2,_=ask("집에 가는 길 알려줘",ta,M+"아파트",rid=rid); ck("같은 request_id·같은 본문 재전송 → 같은 run_id",b2.get("run_id")==r1,s)
    s,b2,_=ask("다른 질문이에요",ta,rid=rid); ck("같은 request_id·다른 본문 → 409",s==409,(b2.get("error") or {}).get("code"))
    s,b3,_=ask(M+"역으로 갈 건데 집에 가는 길 알려줘",ta); r3=b3.get("run_id"); ck("문장 속 역 이름도 Redis로 분리",key(r3)=="1",s)
    s,b,_=call("GET",f"/assistant/runs/{r1}",t=tb); ck("다른 사람 조회 → 403",s==403,s)
    s,b,_=call("GET",f"/assistant/runs/{r1}"); ck("토큰 없음 조회 → 401",s==401,s)
    s,b,_=call("GET",f"/assistant/runs/{r1}",t="x.y.z"); ck("틀린 토큰 조회 → 401",s==401,s)
    s,b,_=ask("아까 경로 알려줘",tb,cv=b1.get("conversation_id")); ck("다른 사람이 같은 대화로 후속 질문 → 거절",s in(403,404),s)
    s,b4,_=ask("집에 가는 길 알려줘",tw,M+"빌라"); r4=b4.get("run_id"); had=key(r4)
    s,b,_=call("DELETE","/me",{"password":PW},tw); ck("보관 중 탈퇴 → 해당 run의 Redis 키 0",s in(200,202,204) and had=="1" and key(r4)=="0",f"탈퇴 {s} {b} 전 {had} 후 {key(r4)}")
finally: sh("docker","unpause","nolw128-agent-worker")
for n,r,b0 in(("명시 목적지",r1,b1),("문장 속 역",r3,b3)):
    s,b=wait(r,ta,None); ck(f"{n}: 종료 뒤 Redis 키 0",key(r)=="0",f"{s} {b.get('run_status')} route={b.get('route')} 답변={str(b.get('answer'))[:90]}")
ck("Redis 전체에 목적지 원문 0",not allredis(),allredis())
d=subprocess.run("docker exec nolw128-db pg_dump -U postgres -d noldaga --data-only -t 'public.assistant*' -t 'public.route*' -t 'public.agent*' | grep -c "+M,shell=True,capture_output=True,text=True).stdout.strip(); ck("DB(챗봇·경로·에이전트 표)에 목적지 원문 0",d=="0",d+"줄")
for c in("w70-lab-api","nolw128-api","nolw128-agent-worker"):
    n=subprocess.run(f"docker logs --since 10m {c} 2>&1 | grep -c {M}",shell=True,capture_output=True,text=True).stdout.strip(); ck(f"로그 {c}에 목적지 원문 0",n=="0",n)
json.dump(R,open(os.path.expanduser("~/tmp/w70/runs/a06.json"),"w"),ensure_ascii=False,indent=1); print(f"합계 {sum(x[1] for x in R)}/{len(R)}")
