"use client";
import { useEffect, useState } from "react";
import { ApiError, apiGet, apiPost } from "@/lib/api/client";
import { HealingFlow } from "./HealingFlow";
import styles from "./Dashboard.module.css";

type Metrics = {requests:number; successes:number; success_rate:number; mean_ms:number; provider_calls:number; peak_concurrency:number; merged:number};
type Trace = {name:string; status:string; started_at:string; duration_ms?:number; input:unknown; output?:unknown};
type Run = {id:string; scenario:string; status:string; started_at:string; trace:Trace[]; result?:{passed:boolean; before:Metrics; after:Metrics}};
const runsPath = "/admin/operations/runs";

function labError(cause: unknown, fallback: string) {
  if (cause instanceof ApiError) {
    if (cause.code === "HEALING_LAB_DISABLED") return cause.message;
    if (cause.status === 401 || cause.status === 403) return "모의 시험을 사용하려면 관리자 계정으로 로그인해 주세요.";
  }
  return fallback;
}

export function AutoHealingDashboard({historyOnly = false}:{historyOnly?:boolean}) {
  const [runs,setRuns] = useState<Run[]>([]);
  const [sourceRun,setRun] = useState<Run|null>(null);
  const [playback,setPlayback] = useState<{id:string; step:number}|null>(null);
  const [selected,setSelected] = useState(0);
  // Presentation timing is separate from backend execution and measured duration.
  useEffect(() => {
    if (historyOnly || !playback || sourceRun?.id !== playback.id) return;
    if (playback.step >= sourceRun.trace.length) return;
    const timer = window.setTimeout(() => {
      setPlayback(current => current ? {...current, step:current.step+1} : null);
      setSelected(Math.min(playback.step+1, sourceRun.trace.length-1));
    }, playback.step === 0 ? 4200 : 1400);
    return () => window.clearTimeout(timer);
  }, [historyOnly, playback, sourceRun?.id, sourceRun?.trace.length]);
  const replaying = !historyOnly && !!playback && playback.id === sourceRun?.id && !!sourceRun && (playback.step < sourceRun.trace.length || sourceRun.status === "running");
  const run: Run|null = replaying && sourceRun && playback ? {
    ...sourceRun,
    status:"running",
    result:undefined,
    trace:sourceRun.trace.slice(0,playback.step+1).map((event,index) => index === playback.step ? {...event,status:"running",output:undefined,duration_ms:undefined} : event),
  } : sourceRun;
  const [scenario,setScenario] = useState("A1");
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  useEffect(() => {
    let disposed = false;
    async function refresh() {
      try {
        const list = await apiGet<Run[]>(runsPath);
        if (!disposed) {setRuns(list); setRun(current => list.find(item => item.id === current?.id) ?? list[0] ?? null); setError("");}
      } catch (cause) {if (!disposed) setError(labError(cause, "모의 시험 기록을 불러올 수 없습니다."));}
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(),700);
    return () => {disposed = true; window.clearInterval(timer);};
  },[]);
  async function start() {
    setBusy(true);setError("");
    try {const created = await apiPost<Run>(runsPath,{scenario}); setRun(created);setPlayback({id:created.id,step:0});setSelected(0);}
    catch (cause) {setError(labError(cause, "실행을 시작하지 못했습니다. 진행 중인 시험을 확인하세요."));}
    finally {setBusy(false);}
  }
  const trace = run?.trace[Math.min(selected,(run?.trace.length ?? 1)-1)];
  return <div className={`${styles.dashboard} space-y-3`}>
    <div><p className="text-xs font-bold text-rose-500">AUTO-HEALING LAB</p><h1 className="mt-2 text-3xl font-black">{historyOnly ? "로컬 시험 실행 기록" : "모의 복구 시험 대시보드"}</h1><p className="mt-3 text-sm leading-6 text-slate-500">격리된 모의 공급원에 요청 24개를 보내고 규칙으로 진단·조치를 선택합니다. 운영 길찾기와 외부 API에는 영향을 주지 않습니다. 실제 Diagnosis·Recovery Agent, 정책 실행, 5분 회복 검증은 아직 연결되지 않았습니다.</p></div>
    {!historyOnly && <>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{[
        ["최근 시험 상태",run?.status ?? "대기","선택된 실행의 상태"],
        ["모의 공급원 유효 응답률",run?.result ? `${run.result.after.success_rate}%` : "—","조치 후 24건 모의 요청 기준"],
        ["평균 응답 시간",run?.result ? `${run.result.after.mean_ms} ms` : "—","복구 적용 후 측정"],
        ["공급원 처리 횟수",run?.result ? `${run.result.after.provider_calls}회` : "—","복구 적용 후 실제 작업 수"],
      ].map(([label,value,hint])=><section key={label} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><p className="text-xs font-bold text-slate-500">{label}</p><p className="mt-4 text-2xl font-black">{value}</p><p className="mt-1 text-[11px] text-slate-400">{hint}</p></section>)}</div>

    </>}
    {error && <p role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{error}</p>}
    {!historyOnly && <section className="flex flex-wrap items-center gap-3 rounded-2xl bg-white p-5 shadow-sm"><label htmlFor="scenario" className="font-bold">시험 시나리오</label><select id="scenario" value={scenario} onChange={e=>setScenario(e.target.value)} className="rounded-xl border p-3"><option value="A1">A-1 동일 요청 · Singleflight</option><option value="A2">A-2 서로 다른 요청 · 동시 처리 제한</option></select><button disabled={busy || run?.status === "running"} onClick={()=>void start()} className="rounded-xl bg-rose-500 px-6 py-3 font-bold text-white disabled:opacity-40">{run?.status === "running" ? "측정 중…" : "시나리오 실행"}</button></section>}
    {historyOnly && <section className="rounded-2xl bg-white p-5 shadow-sm"><h2 className="font-black">저장된 로컬 시험</h2><div className="mt-3 flex flex-wrap gap-2">{runs.length ? runs.map(item=><button key={item.id} onClick={()=>{setRun(item);setSelected(0);}} className={`rounded-xl border px-3 py-2 text-left text-xs ${item.id === run?.id ? "border-rose-400 bg-rose-50" : "border-slate-200"}`}><span className="block font-bold">{item.scenario} · {item.status}</span>{new Date(item.started_at).toLocaleString("ko-KR")}</button>):<p className="text-sm text-slate-400">아직 시험 기록이 없습니다.</p>}</div></section>}
    <div className={historyOnly ? "" : styles.workspace}>
    {!historyOnly && (<section className="min-w-0 overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-sm">
        <div className="border-b border-slate-100 px-6 py-5"><h2 className="text-lg font-black">모의 복구 시험 흐름 <span className="ml-2 rounded-full bg-rose-50 px-3 py-1 text-[10px] text-rose-600">LOCAL LAB</span></h2></div>
        <div className="p-5 md:p-7"><p className="mb-3 text-xs text-slate-500">단계별 보기 · 시험 기록을 첫 단계는 요청 유입부터 표시하고 이후 1.4초 간격으로 진행합니다. 측정 시간은 백엔드 실행 기준입니다.</p><div className="rounded-2xl bg-admin-panel p-5 text-white"><p className="text-[10px] font-bold tracking-[.16em] text-rose-300">{run?.scenario ?? scenario} · MOCK RECOVERY FLOW</p><p className="mt-2 font-bold">{run?.status === "running" ? run.trace.at(-1)?.name ?? "실행 준비 중" : run?.status === "completed" ? "24건 모의 시험 기준 통과" : run?.status === "verification_failed" ? "24건 모의 시험 기준 미달" : "시나리오를 실행해 주세요"}</p></div>
          <HealingFlow trace={run?.trace ?? []} status={run?.status} scenario={run?.scenario ?? scenario} onSelect={setSelected}/>
        </div>
      </section>)}
    <div className="min-w-0 space-y-4">
    {!run && <section className="rounded-2xl border border-slate-200 bg-white p-6"><h2 className="font-black">단계별 트레이스</h2><p className="mt-3 text-sm text-slate-500">시나리오를 실행하면 단계별 입력과 결과가 여기에 표시됩니다.</p></section>}
    {run && <><div className="break-all text-xs text-slate-500">실행 ID: {run.id} · 상태: {run.status} · 프로세스 내부 시험</div><div className="grid gap-4"><section className="rounded-2xl bg-white p-5 shadow-sm"><h2 className="font-black">단계별 트레이스</h2><ol className="mt-4 space-y-2">{run.trace.map((item,index)=><li key={item.name}><button onClick={()=>setSelected(index)} className={`w-full rounded-xl border p-4 text-left ${selected === index ? "border-rose-400 bg-rose-50" : "border-slate-200"}`}><span className="text-sm font-bold">{index+1}. {item.name}</span><span className="mt-2 block text-xs text-slate-500">{item.status} · {item.duration_ms ?? "진행 중"} ms</span></button></li>)}</ol></section><section className="min-w-0 rounded-2xl bg-admin-panel p-5 text-white"><h2 className="font-bold">{trace?.name ?? "실행 대기"}</h2><p className="mt-4 text-xs text-rose-300">입력</p><pre className="mt-2 overflow-auto whitespace-pre-wrap break-words text-xs leading-6">{JSON.stringify(trace?.input,null,2)}</pre><p className="mt-5 text-xs text-emerald-300">결과 · 판단 근거</p><pre className="mt-2 overflow-auto whitespace-pre-wrap break-words text-xs leading-6">{JSON.stringify(trace?.output ?? "실행 중",null,2)}</pre></section></div>
    {run.result && <section className="overflow-auto rounded-2xl bg-white p-5 shadow-sm"><h2 className="font-black">모의 조치 전후 비교 · 24건 시험 {run.result.passed ? "통과" : "실패"}</h2><table className="mt-4 w-full text-left text-sm"><thead><tr><th className="p-3">측정 지표</th><th>모의 조치 전</th><th>모의 조치 후</th></tr></thead><tbody>{([['success_rate','모의 공급원 유효 응답률 (%)'],['mean_ms','평균 응답 시간 (ms)'],['provider_calls','모의 공급원 처리 횟수'],['peak_concurrency','최대 동시 처리'],['merged','병합된 요청']] as const).map(([key,label])=><tr key={key} className="border-t"><td className="p-3">{label}</td><td>{run.result?.before[key]}</td><td className="font-bold text-emerald-700">{run.result?.after[key]}</td></tr>)}</tbody></table><p className="mt-3 text-xs text-slate-500">판정 기준: 모의 요청 24개 모두 유효하고 최대 동시 처리 4개 이하. 평균 응답 시간은 함께 확인하되, 이 통과 결과를 실제 서비스의 5분 정상 복귀로 해석하지 않습니다.</p></section>}</>}
    </div></div>
  </div>;
}
