"use client";
import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api/client";

type Metrics = {requests:number; successes:number; success_rate:number; mean_ms:number; provider_calls:number; peak_concurrency:number; merged:number};
type Trace = {name:string; status:string; started_at:string; duration_ms?:number; input:unknown; output?:unknown};
type Run = {id:string; scenario:string; status:string; started_at:string; trace:Trace[]; result?:{passed:boolean; before:Metrics; after:Metrics}};
const options = {skipAuth:true, headers:{"X-Healing-Lab":"noldaga-local-healing-lab"}};

export function AutoHealingDashboard({historyOnly = false}:{historyOnly?:boolean}) {
  const [runs,setRuns] = useState<Run[]>([]);
  const [run,setRun] = useState<Run|null>(null);
  const [scenario,setScenario] = useState("A1");
  const [selected,setSelected] = useState(0);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  useEffect(() => {
    let disposed = false;
    async function refresh() {
      try {
        const list = await apiGet<Run[]>("/admin/operations/runs",options);
        if (!disposed) {setRuns(list); setRun(current => list.find(item => item.id === current?.id) ?? list[0] ?? null); setError("");}
      } catch {if (!disposed) setError("운영 API에 연결할 수 없습니다. 백엔드 재시작 및 HEALING_LAB_ENABLED=true 설정을 확인하세요.");}
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(),700);
    return () => {disposed = true; window.clearInterval(timer);};
  },[]);
  async function start() {
    setBusy(true);setError("");
    try {const created = await apiPost<Run>("/admin/operations/runs",{scenario},options); setRun(created);setSelected(0);}
    catch {setError("실행을 시작하지 못했습니다. 진행 중인 시험 또는 백엔드 설정을 확인하세요.");}
    finally {setBusy(false);}
  }
  const trace = run?.trace[Math.min(selected,(run?.trace.length ?? 1)-1)];
  return <div className="space-y-6">
    <div><p className="text-xs font-bold text-rose-500">AUTO-HEALING LAB</p><h1 className="mt-2 text-3xl font-black">{historyOnly ? "실행 이력" : "복구 실행 · 상세 트레이스"}</h1><p className="mt-3 text-sm leading-6 text-slate-500">통제된 모의 공급원에 실제 동시 요청을 실행합니다. 진단·복구 선택은 규칙 기반이며 운영 길찾기와 외부 API에는 영향을 주지 않습니다.</p></div>
    {error && <p role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{error}</p>}
    {!historyOnly && <section className="flex flex-wrap items-center gap-3 rounded-2xl bg-white p-5 shadow-sm"><label htmlFor="scenario" className="font-bold">시험 시나리오</label><select id="scenario" value={scenario} onChange={e=>setScenario(e.target.value)} className="rounded-xl border p-3"><option value="A1">A-1 동일 요청 · Singleflight</option><option value="A2">A-2 서로 다른 요청 · 동시 처리 제한</option></select><button disabled={busy || run?.status === "running"} onClick={()=>void start()} className="rounded-xl bg-rose-500 px-6 py-3 font-bold text-white disabled:opacity-40">{run?.status === "running" ? "측정 중…" : "시나리오 실행"}</button></section>}
    <section className="rounded-2xl bg-white p-5 shadow-sm"><h2 className="font-black">저장된 실행</h2><div className="mt-3 flex flex-wrap gap-2">{runs.length ? runs.map(item=><button key={item.id} onClick={()=>{setRun(item);setSelected(0);}} className={`rounded-xl border px-3 py-2 text-left text-xs ${item.id === run?.id ? "border-rose-400 bg-rose-50" : "border-slate-200"}`}><span className="block font-bold">{item.scenario} · {item.status}</span>{new Date(item.started_at).toLocaleString("ko-KR")}</button>):<p className="text-sm text-slate-400">아직 실행 기록이 없습니다.</p>}</div></section>
    {run && <><div className="break-all text-xs text-slate-500">실행 ID: {run.id} · 상태: {run.status} · 프로세스 내부 시험</div><div className="grid gap-5 lg:grid-cols-[.8fr_1.2fr]"><section className="rounded-2xl bg-white p-5 shadow-sm"><h2 className="font-black">단계별 트레이스</h2><ol className="mt-4 space-y-2">{run.trace.map((item,index)=><li key={item.name}><button onClick={()=>setSelected(index)} className={`w-full rounded-xl border p-4 text-left ${selected === index ? "border-rose-400 bg-rose-50" : "border-slate-200"}`}><span className="text-sm font-bold">{index+1}. {item.name}</span><span className="mt-2 block text-xs text-slate-500">{item.status} · {item.duration_ms ?? "진행 중"} ms</span></button></li>)}</ol></section><section className="min-w-0 rounded-2xl bg-[#111525] p-5 text-white"><h2 className="font-bold">{trace?.name ?? "실행 대기"}</h2><p className="mt-4 text-xs text-rose-300">입력</p><pre className="mt-2 overflow-auto whitespace-pre-wrap break-words text-xs leading-6">{JSON.stringify(trace?.input,null,2)}</pre><p className="mt-5 text-xs text-emerald-300">결과 · 판단 근거</p><pre className="mt-2 overflow-auto whitespace-pre-wrap break-words text-xs leading-6">{JSON.stringify(trace?.output ?? "실행 중",null,2)}</pre></section></div>
    {run.result && <section className="overflow-auto rounded-2xl bg-white p-5 shadow-sm"><h2 className="font-black">복구 전후 비교 · 검증 {run.result.passed ? "통과" : "실패"}</h2><table className="mt-4 w-full text-left text-sm"><thead><tr><th className="p-3">측정 지표</th><th>복구 전</th><th>복구 후</th></tr></thead><tbody>{([['success_rate','유효 응답 성공률 (%)'],['mean_ms','평균 응답 시간 (ms)'],['provider_calls','실제 공급원 처리 횟수'],['peak_concurrency','최대 동시 처리'],['merged','병합된 요청']] as const).map(([key,label])=><tr key={key} className="border-t"><td className="p-3">{label}</td><td>{run.result?.before[key]}</td><td className="font-bold text-emerald-700">{run.result?.after[key]}</td></tr>)}</tbody></table><p className="mt-3 text-xs text-slate-500">각 구간 24개 요청, 공급원 처리 용량 4. 동일 부하의 응답 결과를 검증했습니다. 동시 처리 제한은 대기 시간을 늘릴 수 있습니다.</p></section>}</>}
  </div>;
}
