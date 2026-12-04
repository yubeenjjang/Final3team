"use client";
import { useEffect, useState } from "react";
import { FlowCard } from "./FlowCard";
import { Users, Server, ArrowDown, ArrowRight, CheckCircle2, Search, ShieldCheck, TriangleAlert, Wrench } from "lucide-react";

type Event = {status:string; output?:unknown};
export function HealingFlow({trace,status,scenario,onSelect}:{trace:Event[];status?:string;scenario:string;onSelect:(index:number)=>void}) {
  const [arrival,setArrival] = useState({running:false,step:0});
  const initialRunning = trace[0]?.status === "running";
  useEffect(() => {
    if (!initialRunning) return;
    const timer = window.setInterval(() => setArrival(value => ({running:true,step:Math.min(3,(value.running ? value.step : 0)+1)})),850);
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
    {title:"원인 진단",sub:"규칙 기반 진단",icon:Search,detail:scenario === "A1" ? "동일 요청 중복 처리 분석" : "서로 다른 요청의 용량 초과 분석",color:"amber"},
    {title:"복구 조치 선택",sub:"규칙 기반 선택 · 모의 정책",icon:ShieldCheck,detail:action,color:"amber"},
    {title:"모의 조치 적용 · 재실행",sub:"격리된 시험 실행기",icon:Wrench,detail:"조치를 적용하고 같은 모의 요청 24개 재실행",color:"amber"},
    {title:"모의 시험 판정",sub:"24건 유효 응답 · 동시 처리 4개 이하",icon:CheckCircle2,detail:completed ? "24개 응답 유효 · 동시 처리 기준 충족" : failed ? "모의 시험 기준 미달 · 상세 트레이스 확인" : "24건 모의 시험의 응답과 처리량 확인",color:"emerald"},
  ];
  const started = trace.length > 0;
  const introStep = initialRunning ? arrival.running ? arrival.step : 0 : started ? 3 : -1;
  const before = trace[0]?.output as {requests?:number; successes?:number} | undefined;
  const failures = before?.requests !== undefined && before.successes !== undefined ? before.requests-before.successes : undefined;
  return <div className="mt-3 space-y-2">
    <p className="text-[10px] font-bold text-slate-500">사용자 동시 요청 재현 · 아래 API 구간은 격리된 시험 처리 흐름입니다.</p>
    <section className={`rounded-2xl border-2 p-3 ${introStep >= 0 ? "border-sky-300 bg-sky-50" : "border-slate-200 bg-slate-50"}`}>
      <div className="flex items-center gap-2 text-sm font-black"><Users size={18}/>축제 종료 상황 · 모의 요청 24개</div>
      <div aria-label="동시 요청 24개" className="mt-2 grid grid-cols-12 gap-1">{Array.from({length:24},(_,index)=><span key={index} className={`h-2 rounded ${introStep >= 0 ? "bg-sky-400 motion-safe:animate-pulse" : "bg-slate-200"}`}/>)}</div>
      <p className="mt-2 text-[11px] text-slate-600">{scenario === "A1" ? "동일한 출발·도착 조건의 요청 24개" : "서로 다른 조건의 요청 24개"}</p>
    </section>
    <div className="flex items-center justify-center gap-2 text-[10px] font-bold text-sky-600"><ArrowDown size={16}/>경로 요청 전달</div>
    <section className={`rounded-2xl border-2 p-3 ${introStep >= 1 ? "border-sky-300 bg-sky-50" : "border-slate-200 bg-slate-50"}`}><div className="flex items-center gap-2 text-sm font-black"><Server size={18}/>모의 경로 요청 처리</div><p className="mt-1 text-[11px] text-slate-600">격리된 시험 실행기에서 공급원 처리 과정을 재현</p></section>
    <div className="flex items-center justify-center gap-2 text-[10px] font-bold text-rose-500"><ArrowDown size={16}/>24개 작업 동시 실행 · 처리 용량 4</div>
    <FlowCard icon={TriangleAlert} title="오류 발생 · 모의 공급원 처리 용량 초과" className={introStep >= 2 ? "border-rose-400 bg-rose-50 text-rose-800" : "border-slate-200 bg-slate-50 text-slate-400"} detail={failures !== undefined ? `유효 응답 ${before?.successes}개 / 실패 ${failures}개 관측` : introStep >= 2 ? "용량 초과 상황 측정 중 · 최종 실패 건수 확인 대기" : "실행 대기"}/>

    <div className="flex items-center justify-center gap-2 text-[10px] font-bold text-rose-500"><ArrowDown size={16}/>오류 건수·동시 처리량 → Monitoring</div>
    <div className="grid gap-2">{nodes.map(({title,sub,icon:Icon,detail,color},index)=>{
      const visible = reached(index); const active = current === index;
      const palette = !visible ? "border-slate-200 bg-slate-50 text-slate-400" : color === "rose" ? "border-rose-300 bg-rose-50 text-rose-700" : index === 4 && failed ? "border-rose-300 bg-rose-50 text-rose-700" : color === "emerald" ? "border-emerald-300 bg-emerald-50 text-emerald-700" : "border-amber-300 bg-amber-50 text-amber-800";
      return <div key={title} className="relative min-w-0"><FlowCard icon={Icon} title={title} subtitle={sub} detail={detail} onClick={()=>onSelect(index)} className={`${palette} ${active ? "ring-4 ring-rose-200 motion-safe:animate-pulse" : ""}`} status={!visible ? "대기" : active ? "● 진행 중" : index === 0 ? "모의 장애 관측" : index === 3 ? "모의 조치 실행" : index === 4 ? completed ? "모의 기준 통과" : failed ? "모의 기준 미달" : "판정 기록" : "규칙 판단 완료"}/>{index<4 && <><ArrowRight aria-hidden className={`hidden ${reached(index+1) ? "text-rose-500" : "text-slate-300"}`}/><div className="my-2 flex items-center justify-center gap-2 text-[10px] font-bold text-slate-500"><ArrowDown size={16}/>{["모의 장애 지표 → 규칙 진단","진단 결과 → 규칙 기반 선택","모의 조치 → 시험 실행","동일 부하 재실행 → 모의 기준 판정"][index]}</div></>}</div>;
    })}</div>
  </div>;
}
