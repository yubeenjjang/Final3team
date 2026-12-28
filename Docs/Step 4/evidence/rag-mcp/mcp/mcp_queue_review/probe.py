from datetime import datetime,timezone
import http.cookiejar,json,time,uuid,os
from pathlib import Path
from urllib.request import build_opener,HTTPCookieProcessor,Request
from urllib.error import HTTPError
from sqlalchemy import text
from shared.db import session
base='http://mcp-api:8000'
client=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
def http(path,body=None,token=None):
    headers={'Content-Type':'application/json'}
    if token: headers['X-Run-Access-Token']=token
    req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
    try:
        with client.open(req,timeout=5) as response: return response.status,json.load(response)
    except HTTPError as e:
        data=json.load(e)
        raise RuntimeError('review HTTP status '+str(e.code)+' code '+str((data.get('error') or {}).get('code')))
def ask(label,message,fid):
    body={'request_id':'mcpqueue-'+uuid.uuid4().hex,'message':message,'context':{'festival_id':fid}}
    started=time.monotonic()
    status,accepted=http('/api/v1/assistant/query',body)
    assert status==202
    states=[accepted['run_status']]
    for _ in range(90):
        status,result=http(accepted['status_url'],token=accepted['run_access_token'])
        if result['run_status'] not in states: states.append(result['run_status'])
        if result['run_status'] in ('succeeded','failed'): break
        time.sleep(.5)
    assert result['run_status']=='succeeded',result.get('error')
    summary={k:result[k] for k in ('run_id','run_status','used_tools','queued_at','started_at','ended_at','is_mock')}
    summary.update(label=label,observed_states=states,client_elapsed_s=round(time.monotonic()-started,3))
    return summary,result,body,accepted
summary={'code_commit':os.environ.get('MCP_REVIEW_SOURCE_COMMIT','fc0b65c'),'runner_commit':'f5d2da3','model':'fixed_completion_fixture','api_provider':'mock','started_at':datetime.now(timezone.utc).isoformat(),'cases':[]}
normal,result,body,accepted=ask('weather_success','선택한 축제 날씨 알려줘','fst_000001')
assert result['answer']=='시험용 날씨 결과를 확인했습니다.'
assert result['used_tools']==[{'tool':'get_weather','ok':True,'error_code':None}]
summary['cases'].append(normal)
_,before=http('/_review/tool-calls')
_,replay=http('/api/v1/assistant/query',body)
assert replay['run_id']==accepted['run_id']
_,after=http('/_review/tool-calls')
assert before==after
summary['same_request_replay']={'same_run_id':True,'additional_http_tool_calls':0}
emergency,result,_,_=ask('emergency_first','지금 위협받고 있어요','fst_000001')
assert '112' in result['answer'] and result['used_tools']==[]
summary['cases'].append(emergency)
_,after_emergency=http('/_review/tool-calls')
assert after_emergency==after
failed,result,_,_=ask('upstream_error','선택한 축제 날씨 알려줘','fst_000002')
assert result['used_tools']==[{'tool':'get_weather','ok':False,'error_code':'UPSTREAM_UNAVAILABLE'}]
assert result['answer']=='시험용 날씨 도구를 확인할 수 없습니다.'
summary['cases'].append(failed)
_,calls=http('/_review/tool-calls')
assert calls==[{'tool':'get_weather','festival_id':'fst_000001'},{'tool':'get_weather','festival_id':'fst_000002'}]
summary['upstream_http_calls']=calls
ids=[case['run_id'] for case in summary['cases']]
with session._service_engine().connect() as db:
    rows=db.execute(text('SELECT run_id,run_status,attempt,started_at IS NOT NULL AND ended_at IS NOT NULL AS timestamps_saved FROM public.assistant_runs WHERE run_id IN (:a,:b,:c)'),dict(zip(('a','b','c'),ids))).mappings().all()
    summary['db_rows']=[dict(row) for row in rows]
    assert len(rows)==3 and all(row['attempt']==1 and row['run_status']=='succeeded' and row['timestamps_saved'] for row in rows)
summary['finished_at']=datetime.now(timezone.utc).isoformat()
Path('/tmp/queue-proof.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(summary,ensure_ascii=False,indent=2))
