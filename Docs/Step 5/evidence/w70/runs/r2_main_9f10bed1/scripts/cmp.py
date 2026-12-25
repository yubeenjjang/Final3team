"""이전(ea879c4d)과 이번(abe9fabd) 결과 파일을 비교한다. 매번 바뀌는 값(ID·시각·이메일·시간)은 가린다."""
import json,os,re,glob,sys
R=os.path.expanduser('~/tmp/w70/runs/'); A,B=R+'s2s7/',R+'int_abe9fabd/login/'
def n(v):
    s=v if isinstance(v,str) else json.dumps(v,ensure_ascii=False,sort_keys=True)
    s=re.sub(r'\b(cpo|crm|cap|cms|usr|cmp|msg|cht|chr|fst|req|rr|run|app|frd|room|cnv|not|ntf|rpt)_\w+','<id>',s); s=re.sub(r'[0-9a-f]{8}-[0-9a-f-]{27}','<uuid>',s)
    s=re.sub(r'\b\w{1,8}my[01]\w{6}\b','<name>',s); s=re.sub(r'[\w.+-]+@example\.test','<mail>',s); s=re.sub(r'\d{4}-\d\d-\d\d(T[\d:.]+(Z|\+\d\d:\d\d)?)?','<t>',s); s=re.sub(r'\d\d:\d\d(:\d\d)?','<t>',s); return s
def flat(x,p=''):
    if isinstance(x,dict):
        for k,v in x.items(): yield from flat(v,p+'/'+str(k))
    elif isinstance(x,list):
        for i,v in enumerate(x): yield from flat(v,f'{p}[{i}]')
    else: yield p,n(x)
for f in sorted(glob.glob(B+'*_result.json')):
    b=os.path.basename(f); o=A+b
    if not os.path.exists(o): print(b,'이전 결과 없음'); continue
    x,y=dict(flat(json.load(open(o)))),dict(flat(json.load(open(f)))); d=[k for k in {**x,**y} if x.get(k)!=y.get(k) and not re.search(r'(ms|sec|elapsed|_at|_s)$',k)]
    print(b,'항목',len(y),'차이',len(d))
    for k in d[:int(sys.argv[1]) if len(sys.argv)>1 else 8]: print('   ',k[-70:],'|',str(x.get(k))[:110],'→',str(y.get(k))[:110])
