"use client";
import { useEffect, useState } from "react";
import { Users, Server, Activity, ArrowDown, ArrowRight, CheckCircle2, RotateCcw, Search, ShieldCheck, TriangleAlert, Wrench } from "lucide-react";

type Event = {status:string; output?:unknown};
export function HealingFlow({trace,status,scenario,onSelect}:{trace:Event[];status?:string;scenario:string;onSelect:(index:number)=>void}) {
  const [arrival,setArrival] = useState(0);
  const initialRunning = trace[0]?.status === "running";
  useEffect(() => {
    if (!initialRunning) return;
    setArrival(0);
    const timer = window.setInterval(() => setArrival(value => Math.min(3,value+1)),850);
    return () => window.clearInterval(timer);
  },[initialRunning]);
  const completed = status === "completed";
  const failed = status === "failed" || status === "verification_failed";
  const current = trace.findIndex(event=>event.status === "running");
  const reached = (index:number) => trace.length > index;
  const observed = trace[0]?.status === "completed";
  const action = scenario === "A1" ? "Singleflight로 동일 요청 병합" : "동시 처리 4개 제한 · 나머지는 대기";
  const nodes = [
    {title:"장애 감지",sub:"Monitoring",icon:TriangleAlert,detail:observed ? "요청 24개 중 유효 응답 실패 관측" : "요청 폭주와 오류 측정",color:"rose"},
    {title:"원인 진단",sub:"Diagnosis Agent · 규칙 기반",icon:Search,detail:scenario === "A1" ? "동일 요청 중복 처리 분석" : "서로 다른 요청의 용량 초과 분석",color:"amber"},
    {title:"복구 조치 선택",sub:"Recovery Agent / Policy · 규칙 기반",icon:ShieldCheck,detail:action,color:"amber"},
    {title:"복구 적용 · 재실행",sub:"Executor",icon:Wrench,detail:"조치를 적용하고 같은 요청 24개 재실행",color:"amber"},
    {title:"정상화 검증",sub:"Verify",icon:CheckCircle2,detail:completed ? "24개 응답 유효 · 동시 처리 기준 충족" : failed ? "정상화 확인 실패 · 상세 트레이스 확인" : "복구 후 성공률과 처리량 검증",color:"emerald"},
  ];
  const started = trace.length > 0;
  const introStep = initialRunning ? arrival : started ? 3 : -1;
  const before = trace[0]?.output as {requests?:number; successes?:number} | undefined;
  const failures = before?.requests !== undefined && before.successes !== undefined ? before.requests-before.successes : undefined;
  return <div className="mt-3 space-y-2">
    <p className="text-[10px] font-bold text-slate-500">사용자 동시 요청 재현 · 아래 API 구간은 격리된 시험 처리 흐름입니다.</p>
    <section className={`rounded-2xl border-2 p-3 ${introStep >= 0 ? "border-sky-300 bg-sky-50" : "border-slate-200 bg-slate-50"}`}>
      <div className="flex items-center gap-2 text-sm font-black"><Users size={18}/>축제 종료 · 사용자 24명 동시 요청</div>
      <div aria-label="동시 요청 24개" className="mt-2 grid grid-cols-12 gap-1">{Array.from({length:24},(_,index)=><span key={index} className={`h-2 rounded ${introStep >= 0 ? "bg-sky-400 motion-safe:animate-pulse" : "bg-slate-200"}`}/>)}</div>
      <p className="mt-2 text-[11px] text-slate-600">{scenario === "A1" ? "동일한 출발·도착 조건의 요청 24개" : "서로 다른 조건의 요청 24개"}</p>
    </section>
    <div className="flex items-center justify-center gap-2 text-[10px] font-bold text-sky-600"><ArrowDown size={16}/>경로 요청 전달</div>
    <section className={`rounded-2xl border-2 p-3 ${introStep >= 1 ? "border-sky-300 bg-sky-50" : "border-slate-200 bg-slate-50"}`}><div className="flex items-center gap-2 text-sm font-black"><Server size={18}/>길찾기 API → 경로 처리 계층</div><p className="mt-1 text-[11px] text-slate-600">API가 요청을 받아 공급원으로 전달하는 과정 재현</p></section>
    <div className="flex items-center justify-center gap-2 text-[10px] font-bold text-rose-500"><ArrowDown size={16}/>24개 작업 동시 실행 · 처리 용량 4</div>
    <section className={`rounded-2xl border-2 p-3 ${introStep >= 2 ? "border-rose-400 bg-rose-50 text-rose-800" : "border-slate-200 bg-slate-50 text-slate-400"}`}><div className="flex items-center gap-2 text-sm font-black"><TriangleAlert size={18}/>오류 발생 · 모의 공급원 처리 용량 초과</div><p className="mt-1 text-[11px]">{failures !== undefined ? `유효 응답 ${before?.successes}개 / 실패 ${failures}개 관측` : introStep >= 2 ? "용량 초과 상황 측정 중 · 최종 실패 건수 확인 대기" : "실행 대기"}</p></section>
    <div className="flex items-center justify-center gap-2 text-[10px] font-bold text-rose-500"><ArrowDown size={16}/>오류 건수·동시 처리량 → Monitoring</div>
    <div className="grid gap-2">{nodes.map(({title,sub,icon:Icon,detail,color},index)=>{
      const visible = reached(index); const active = current === index;
      const palette = !visible ? "border-slate-200 bg-slate-50 text-slate-400" : color === "rose" ? "border-rose-300 bg-rose-50 text-rose-700" : index === 4 && failed ? "border-rose-300 bg-rose-50 text-rose-700" : color === "emerald" ? "border-emerald-300 bg-emerald-50 text-emerald-700" : "border-amber-300 bg-amber-50 text-amber-800";
      return <div key={title} className="relative min-w-0"><button onClick={()=>onSelect(index)} className={`w-full rounded-2xl border-2 p-3 text-left transition-all ${palette} ${active ? "ring-4 ring-rose-200 motion-safe:animate-pulse" : ""}`}><Icon size={18}/><p className="mt-1 text-[10px] font-bold tracking-wide">{sub}</p><p className="mt-1 text-sm font-black">{title}</p><p className="mt-1 text-[11px] leading-4">{detail}</p><p className="mt-1 text-[10px] font-black">{!visible ? "대기" : active ? "● 진행 중" : index === 0 ? "장애 관측" : index === 3 ? "복구 조치 실행됨" : index === 4 ? completed ? "정상화 확인" : failed ? "검증 실패" : "검증 기록" : "분석 완료"}</p></button>{index<4 && <><ArrowRight aria-hidden className={`hidden ${reached(index+1) ? "text-rose-500" : "text-slate-300"}`}/><div className="my-2 flex items-center justify-center gap-2 text-[10px] font-bold text-slate-500"><ArrowDown size={16}/>{["장애 지표 → 진단 요청","진단 결과 → 복구 전략 선택","허용된 조치 → 실행 요청","재실행 결과 → 정상화 검증"][index]}</div></>}</div>;
    })}</div>
    <div className={`rounded-2xl border-2 p-3 ${reached(3) ? "border-amber-300 bg-amber-50" : "border-dashed border-slate-200 bg-slate-50"}`}>
      <div className="flex flex-wrap items-center gap-3 text-sm font-black text-slate-800"><RotateCcw className={current === 3 ? "text-amber-600 motion-safe:animate-spin" : "text-amber-600"} size={22}/><span>복구 조치 적용</span><ArrowRight size={18}/><span>동일 부하 다시 요청</span><ArrowRight size={18}/><span>응답 결과 재검증</span></div>
      <p className="mt-2 text-xs leading-4 text-slate-600">{reached(3) ? `적용 조치: ${action}. 최초 실패를 관측한 조건과 같은 부하로 다시 측정합니다.` : "장애를 관측한 뒤 복구 조치를 적용하는 구간입니다. 조치 선택 단계 이후 활성화됩니다."}</p>
    </div>
    <div role="status" className={`flex items-start gap-3 rounded-2xl p-3 ${completed ? "bg-emerald-100 text-emerald-900" : failed ? "bg-rose-100 text-rose-900" : observed ? "bg-amber-100 text-amber-900" : "bg-slate-100 text-slate-600"}`}>
      {completed ? <CheckCircle2 size={22}/> : failed ? <TriangleAlert size={22}/> : <Activity size={22}/>}
      <div><p className="text-sm font-black">{completed ? "장애 관측 → 복구 적용 → 정상화 검증 완료" : failed ? "복구 실행 또는 검증 실패" : observed ? "장애가 관측되어 복구 흐름을 진행합니다" : "시나리오 실행을 기다리고 있습니다"}</p><p className="mt-1 text-xs leading-4">{failed ? "자동 재진단 반복은 아직 구현되지 않았습니다. 상세 트레이스에서 실패 원인을 확인하세요." : completed ? "초록색은 정상화 검증 결과입니다. 빨간색 장애 관측 기록은 원인과 함께 남겨 둡니다." : "각 단계를 누르면 오른쪽에서 해당 단계의 입력과 판단 근거를 확인할 수 있습니다."}</p></div>
    </div>
  </div>;
}
