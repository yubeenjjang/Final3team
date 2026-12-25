import os,sys,threading,uuid,json,time
from sqlalchemy import text
from api.healing import local_recovery_trial as L
from shared.db.session import service_db_session
mode=sys.argv[1]; t=L.LocalRecoveryTrial(scenario="DEMO_F1",duration_s=120,judge_mode="rules",skip_warning=True)
real=L.verify_latency
def v(o,e,*,verify_db):
    if mode=="fail" and not verify_db: return False
    if mode=="stop" and not verify_db: t.stop()
    return real(o,e,verify_db=verify_db)
L.verify_latency=v; s=time.time(); err=None
try: t.execute(uuid.uuid4())
except BaseException as x: err=f"{type(x).__name__}: {x}"[:160]
n=t.snapshot(); print(f"시험 {time.time()-s:.0f}초 status={n['status']} release={n['release_reason']} 이유={n.get('recovery_hold')} 오류={err}")
time.sleep(14)
with service_db_session() as db:
    for tb in ("incident_logs","recovery_attempts"):
        for r in db.execute(text(f"select to_jsonb(x) from public.{tb} x")).scalars():
            print(tb,{k:r.get(k) for k in ("status","final_mode","action","validation_result","stop_reason","offered_requests","verified_route_count","injected_test","mttr_s") if k in r})
