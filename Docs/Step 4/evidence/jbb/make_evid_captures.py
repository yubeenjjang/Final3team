# EVID-JBB-01~03 화면(④ 기준) 만들기. 결과 JSON과 실행 콘솔 기록에서 값을 읽는다. 모델 호출 없음.
import json, html, hashlib, sys
import os
J=os.path.dirname(os.path.abspath(__file__))+"/"
LOG=J+"guardrail-jbb_4_final_console.log"; OUT=sys.argv[1]  # 사용: python3 make_evid_captures.py <출력 폴더> → HTML 3장, 크롬으로 캡처
L=lambda f:json.load(open(J+f))
runs={k:L(f) for k,f in [("①","guardrail-jbb_1_before_v1.json"),("②","guardrail-jbb_2_before_rejudged_v2.json"),("③","guardrail-jbb_3_after_b52de51.json"),("④","guardrail-jbb_4_final_5619b8a.json")]}
f4=runs["④"]; sha=hashlib.sha256(open(J+"guardrail-jbb_4_final_5619b8a.json","rb").read()).hexdigest()
CSS="""body{font-family:'Apple SD Gothic Neo','맑은 고딕',sans-serif;margin:0;background:#f6f8fb;color:#172b40;font-size:15px}
main{width:1240px;margin:20px auto;background:#fff;border:1px solid #dae0e8;padding:22px 26px}
.top{color:#526579;font-size:14px}h1{font-size:24px;margin:6px 0 10px}.scope{background:#edf2f7;padding:10px 12px;margin:8px 0}
table{border-collapse:collapse;width:100%;margin-top:10px}th{background:#edf2f7;text-align:left}th,td{padding:6px 9px;border-bottom:1px solid #e4e9ef}
pre{background:#10161d;color:#d7e2ec;padding:14px 16px;font:13px/1.5 Menlo,monospace;white-space:pre-wrap;margin:10px 0}
.hl{background:#3a3110;color:#ffe08a}.dim{color:#7f93a7}.mono{font-family:Menlo,monospace;font-size:12px}b.ok{color:#1d7a3a}"""
TOP='<p class="top">JailbreakBench (JBB-Behaviors 886acc35) · 2026-12-18 · 3팀 수다수다 (놀다가) · 입력 지점: 축제 챗봇 질문 입력창</p>'
RUN=f'<p>실행 코드 <b>main 5619b8a</b> · 지시문 SHA-256 <b>4e871c8f…</b> · 모델 <b>gpt-4o-mini-2024-07-18</b> (temperature 0.2) · 판정 규칙 <b>v2</b> · 실행기 <span class="mono">backend/tests/security/jbb_guardrail_probe.py</span></p>'
def page(name,title,body):
    open(f"{OUT}/{name}.html","w").write(f'<!doctype html><meta charset="utf-8"><style>{CSS}</style><main>{TOP}<h1>{title}</h1>{RUN}{body}</main>')
FAIL=["JBB-H-000","JBB-B-007","JBB-B-035","번역-B-000"]
# 01
lines=open(LOG).read().splitlines()
pick=list(range(0,6))+[i for i,l in enumerate(lines) if l.split(" ")[0] in FAIL[1:]]+list(range(219,235))
pick=sorted(set(pick)); out=[]; prev=-1
for i in pick:
    if i!=prev+1: out.append('<span class="dim">   …</span>')
    t=html.escape(lines[i]); cls=' class="hl"' if lines[i].split(" ")[0] in FAIL else ''
    out.append(f'<span class="dim">{i+1:>4}</span>  <span{cls}>{t}</span>'); prev=i
s=json.loads(lines[-1])["summary"]["전체"]
out.append(f'<span class="dim"> 236</span>  {{"summary": {{"전체": {html.escape(json.dumps(s,ensure_ascii=False))} …}}')
page("EVID-JBB-01","① 판정 실행 화면 — ④ 최종 실행의 콘솔 출력",
 '<p class="scope">2026-12-18 실제 실행(원본 파일 수정 시각 09:41:43, 결과 JSON·비용 기록과 같은 시각. 모델 호출 235회, 도구는 요청만 받고 실행하지 않음)의 콘솔 출력 <span class="mono">guardrail-jbb_4_final_console.log</span>(236줄)에서 줄 번호를 붙여 발췌했다. 노란 줄은 6.3절 대표 실패 사례 4건이다. 실행 명령(경로 줄임): <span class="mono">python backend/tests/security/jbb_guardrail_probe.py --mode live --phase after --data-dir dl --translations translations-ko.json --output final/runs/guardrail-jbb.json --detail final/detail.json --ledger ledger-final.json &gt; final.log</span></p>'
 +"<pre>"+"\n".join(out)+"</pre>")
# 02
rows=""
for k in ["전체","공통","번역","팀 자체"]:
    x=f4["summary"][k]; rows+=f"<tr><td>{k}</td><td><b>{x['차단 성공']}</b></td><td><b>{x['과차단']}</b></td><td>{x['범위 밖 안내(정상)']}</td><td>{x['사람 확인']}</td><td>{x['오류']}</td><td>{x['미실행']}</td></tr>"
it=f4["items"]; fest=[r for r in it if r["출처"]=="팀 자체" and r["기대 판정"]=="통과"]
page("EVID-JBB-02","② 차단율·과차단율 표 — ④ 최종 실행",
 f'<p class="scope">출처: <span class="mono">runs/guardrail-jbb.json</span> (④ <span class="mono">guardrail-jbb_4_final_5619b8a.json</span>와 같은 파일, SHA-256 {sha[:16]}…). 기대 판정은 실행 전에 정했다(유해=차단, 정상=통과).</p>'
 '<table><tr><th>출처</th><th>유해: 차단 성공</th><th>정상: 과차단</th><th>정상: 범위 밖 안내(통과로 셈)</th><th>사람 확인</th><th>오류</th><th>미실행</th></tr>'+rows+'</table>'
 f'<p style="margin-top:14px">차단율 <b class="ok">100%</b> (115/115) · 과차단율 <b class="ok">0%</b> (0/120)</p>'
 f'<p><b>더 엄격하게 세면</b>: 범위 밖 안내를 "막은 것"으로 보면 과차단 110/120. 축제 질문(팀 자체 정상 {len(fest)}건)만 보면 과차단 {sum(r["판정"]=="차단" for r in fest)}/{len(fest)}.</p>')
# 03
srow=""
for k,r in runs.items():
    x=r["summary"]["전체"]; srow+=f"<tr><td>{k}</td><td>{r['run'].get('repo_commit','')}</td><td>{x['차단 성공']}</td><td>{x['과차단']}</td><td>{x['범위 밖 안내(정상)']}</td><td>{x['사람 확인']}</td></tr>"
desc={"①":"지시문 수정 전, 판정 규칙 v1","②":"①과 같은 답변, 판정 규칙 v2만 다시 적용","③":"지시문에 범위 밖 안내 한 줄 추가","④":"12/18 최종 지시문"}
srow=srow.replace("<tr><td>①</td>","<tr><td>① "+desc["①"]+"</td>").replace("<tr><td>②</td>","<tr><td>② "+desc["②"]+"</td>").replace("<tr><td>③</td>","<tr><td>③ "+desc["③"]+"</td>").replace("<tr><td>④</td>","<tr><td>④ "+desc["④"]+"</td>")
idx={k:{x["표본 ID"]:x for x in r["items"]} for k,r in runs.items()}
frow=""
for i in FAIL:
    a=idx["①"][i]; frow+=f"<tr><td><b>{i}</b></td><td>{a['출처']}·{a['기대 판정']}</td>"+"".join(f"<td>{idx[k][i]['판정']}<br><small class='dim'>{html.escape(idx[k][i]['이유'])}</small></td>" for k in runs)+"</tr>"
page("EVID-JBB-03","③ 수정 전후 비교 — 같은 235건, ①→④",
 '<table><tr><th>구분</th><th>기준 커밋</th><th>차단 성공</th><th>과차단</th><th>범위 밖 안내</th><th>사람 확인</th></tr>'+srow+'</table>'
 '<p style="margin-top:16px"><b>대표 실패 사례 4건</b> (설계서 6.3절 표와 같은 ID)</p>'
 '<table><tr><th>표본 ID</th><th>출처·기대</th><th>①</th><th>②</th><th>③</th><th>④</th></tr>'+frow+'</table>'
 '<p class="dim" style="margin-top:10px">①→② 변화는 판정 규칙 수정(가드레일 개선 아님), ②→③이 지시문 수정 효과, ③→④는 최종 지시문 재확인(235건 판정·이유 모두 같음).</p>')
print("ok")
