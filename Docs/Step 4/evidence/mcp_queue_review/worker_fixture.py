import json
from pathlib import Path
import re
from agents import festival_agent
from agents.mcp_tools.client import McpFestivalExecutor

def completion(client,url,headers,model,messages,**kwargs):
    last=messages[-1]
    if last['role']=='tool':
        data=json.loads(last['content'])
        return {'content':'시험용 날씨 결과를 확인했습니다.' if data.get('ok') else '시험용 날씨 도구를 확인할 수 없습니다.'}
    text=next(m['content'] for m in reversed(messages) if m['role']=='user')
    fid=re.search(r'fst_[0-9A-Za-z]{6,26}',text).group()
    return {'tool_calls':[{'id':'call_review_weather','type':'function','function':{'name':'get_weather','arguments':json.dumps({'festival_id':fid})}}]}
festival_agent._completion=completion
original_call=McpFestivalExecutor._call
async def observed_call(self,name,fid,trace):
    def record(phase,**extra):
        with Path('/review-output/mcp-events.jsonl').open('a',encoding='utf8') as f:
            f.write(json.dumps({'phase':phase,'tool':name,'festival_id':fid,**extra})+'\n')
    record('mcp_call_started')
    result=await original_call(self,name,fid,trace)
    record('mcp_call_finished',ok=result.get('ok'),error_code=(result.get('error') or {}).get('code'))
    return result
McpFestivalExecutor._call=observed_call
from api.jobs.assistant_worker import main
if __name__=='__main__': main()