import Link from "next/link";
import { Activity, AlertTriangle, CalendarDays, Users, Cable, History, MessagesSquare, Flag, ArrowUpRight } from "lucide-react";
const groups = [
 {title:"운영관리", description:"복구 실행과 장애 대응, 외부 연동 상태를 확인합니다.", items:[
  {href:"/admin/operations",title:"Auto-Healing 모의 시험",description:"모의 부하 · 규칙 기반 조치 · 상세 트레이스",status:"로컬 시험 연결",icon:Activity},
  {href:"/admin/operations/incidents",title:"로컬 시험 실행 기록",description:"모의 부하 시험과 규칙 기반 조치 결과 조회",status:"로컬 시험 연결",icon:AlertTriangle},
  {href:"/admin/api-management",title:"외부 API 현황",description:"공급원 연결 · 호출 한도 · 수집 상태",status:"연결 준비",icon:Cable},
  {href:"/admin/audit-logs",title:"관리자 활동 기록",description:"관리 작업의 담당자·시각·변경 내역",status:"연결 준비",icon:History},
 ]},
 {title:"서비스관리",description:"축제 정보와 회원·동행 콘텐츠를 관리합니다.",items:[
  {href:"/admin/festival-management",title:"축제·행사 관리",description:"공개 상태 · 정보 수정 · 수집 데이터 검토",status:"연결 준비",icon:CalendarDays},
  {href:"/admin/members",title:"회원 관리",description:"회원 조회 · 계정 상태 · 정지 및 해제",status:"연결 준비",icon:Users},
  {href:"/admin/companions",title:"동행 모집글 관리",description:"모집 상태 · 게시글 조회 · 처리 이력",status:"연결 준비",icon:MessagesSquare},
  {href:"/admin/reports",title:"신고 관리",description:"접수된 신고 검토 · 조치 · 처리 사유",status:"연결 준비",icon:Flag},
 ]},
];
export default function AdminIndexPage() {
 return <div className="space-y-7"><div><p className="text-xs font-black tracking-[.18em] text-rose-500">ADMIN OVERVIEW</p><h1 className="mt-2 text-3xl font-black">운영 대시보드</h1><p className="mt-2 text-sm text-slate-500">놀다가의 운영과 서비스 관리 기능을 한곳에서 확인하세요.</p></div>
 <div className="rounded-2xl border border-amber-200 bg-amber-50 px-5 py-4 text-sm leading-6 text-amber-900">현재 Auto-Healing 화면과 실행 기록은 격리된 규칙 기반 모의 시험에 연결되어 있습니다. 실제 Diagnosis·Recovery Agent와 정책 실행·5분 회복 검증은 후속 연결 예정입니다. 나머지 관리 화면은 API 연결 준비 상태입니다.</div>
 {groups.map(group=><section key={group.title}><h2 className="text-lg font-black">{group.title}</h2><p className="mt-1 text-xs text-slate-500">{group.description}</p><div className="mt-4 grid gap-4 sm:grid-cols-2">{group.items.map(({href,title,description,status,icon:Icon})=><Link key={href} href={href} className="group rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-rose-300 hover:shadow-md"><div className="flex items-center justify-between"><span className="grid h-10 w-10 place-items-center rounded-xl bg-rose-50 text-rose-500"><Icon size={20}/></span><ArrowUpRight size={18} className="text-slate-300 group-hover:text-rose-500"/></div><h3 className="mt-4 font-black">{title}</h3><p className="mt-2 text-xs leading-5 text-slate-500">{description}</p><span className={`mt-4 inline-block rounded-full px-2.5 py-1 text-[10px] font-bold ${status === "로컬 시험 연결" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"}`}>{status}</span></Link>)}</div></section>)}
 </div>;
}
