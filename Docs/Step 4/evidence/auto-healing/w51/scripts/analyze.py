import json, glob, statistics as st
from datetime import datetime, timedelta
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
out=[]
for f in sorted(glob.glob('runs/b0_*.json')):
    if f.endswith(('.server.json','.incidents.json')): continue
    n=f[5:-5]; r=json.load(open(f)); m=r['manifest']
    srv=json.load(open(f'runs/{n}.server.json')); inc=json.load(open(f'runs/{n}.incidents.json'))
    t0=ts(m['started_at']); P=m['phase_s']; fs, fe = t0+timedelta(seconds=P), t0+timedelta(seconds=2*P)
    ph=lambda w: 'baseline' if ts(w['window_at'])<fs-timedelta(seconds=5) else ('fault' if ts(w['window_at'])<fe-timedelta(seconds=5) else 'after')
    by={k:[w for w in srv if ph(w)==k] for k in ('baseline','fault','after')}
    p95=lambda ws: round(st.median([w['p95_ms'] for w in ws if w['p95_ms'] is not None])) if any(w['p95_ms'] is not None for w in ws) else None
    det=ts(inc[0]['detected_at']) if inc else None
    # 정상 복귀: 주입 종료 뒤 p95<=3000·표본 있는 창이 30개(5분) 연속인 구간의 끝
    after=sorted(by['after'],key=lambda w:w['window_at']); run=0; back=None; first_ok=None
    for w in after:
        ok=w['p95_ms'] is not None and w['p95_ms']<=3000 and w['offered_requests']>0
        run=run+1 if ok else 0
        if ok and first_ok is None: first_ok=ts(w['window_at'])
        if run==30: back=ts(w['window_at'])+timedelta(seconds=10); break
    imp=r['impact_30s']
    out.append(dict(run=n, scenario=m['scenario'], seed=m['seed'], rps=m['offered_rps'], delay_s=m['fault']['delay_s'], phase_s=P,
        server_windows=len(srv), windows_with_samples={k:sum(1 for w in v if w['valid_completed_count']>0) for k,v in by.items()},
        min_completed_per_window_fault=min((w['valid_completed_count'] for w in by['fault']),default=None),
        p95_median_ms={k:p95(v) for k,v in by.items()},
        client_valid_rate={k:round(imp[k]['valid_completed_rate'],3) for k in ('baseline','fault','after_action')},
        client_error_rate={k:round(imp[k]['error_rate'],3) for k in ('baseline','fault','after_action')},
        incidents=len(inc), detection_s=round((det-fs).total_seconds(),1) if det else None,
        incident_status=inc[0]['status'] if inc else None, detection_rule=inc[0]['detection_rule'] if inc else None,
        first_normal_after_end_s=round((first_ok-fe).total_seconds(),1) if first_ok else None,
        normal_5min_confirmed=back is not None, mttr_s=round((back-det).total_seconds(),1) if (back and det) else None))
json.dump(out,open('summary.json','w'),ensure_ascii=False,indent=1)
for o in out: print(o['run'], '| 사건',o['incidents'],'감지',o['detection_s'],'초 | p95',o['p95_median_ms'],'| 완료율',o['client_valid_rate'],'| 오류율',o['client_error_rate']['fault'],'| 장애창 최소완료',o['min_completed_per_window_fault'],'| 복귀',o['first_normal_after_end_s'],'5분확인',o['normal_5min_confirmed'],'MTTR',o['mttr_s'], o['incident_status'])
