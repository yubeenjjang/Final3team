from fastapi.responses import JSONResponse
from api.main import app
calls=[]
@app.middleware('http')
async def review_calls(request, call_next):
    path=request.url.path
    if path.startswith('/api/v1/festivals/') and path.endswith('/weather'):
        calls.append({'tool':'get_weather','festival_id':path.split('/')[-2]})
        if path.split('/')[-2]=='fst_000002':
            return JSONResponse({'error':{'code':'UPSTREAM_UNAVAILABLE','message':'시험용 공급원 오류','retryable':False}},status_code=503)
    return await call_next(request)
@app.get('/_review/tool-calls')
async def tool_calls():
    return calls