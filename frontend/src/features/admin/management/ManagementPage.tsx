import Link from "next/link";
import { ArrowLeft, Link2Off, CheckCircle2 } from "lucide-react";
const pages = {
 "api-management": {group:"운영관리",title:"외부 API 현황",description:"외부 공급원의 연결 상태와 호출량, 축제 데이터 수집 상태를 확인하는 화면입니다.",fields:["공급원별 연결 상태와 최근 실패","오늘 호출량·설정 한도·잔여량","최근 축제 수집 시각·추가 및 수정 건수","수집 실패 원인과 최근 작업 결과"],note:"실제 사용량과 수집 상태 조회 API를 연결한 뒤 표시합니다."},
 "audit-logs": {group:"운영관리",title:"관리자 활동 기록",description:"관리자가 수행한 조회·수정·조치 내역을 확인하는 화면입니다.",fields:["작업 시각과 관리자 식별 정보","처리 대상과 수행 작업","변경 내용과 처리 사유","처리 성공·실패 결과"],note:"감사 기록 조회 API 연결이 필요합니다. Auto-Healing 시험 이력과 별도 기록입니다."},
 "festival-management": {group:"서비스관리",title:"축제·행사 관리",description:"등록된 축제·행사 정보와 공개 상태를 관리하는 화면입니다.",fields:["축제명·지역·기간·공개 상태 검색","축제 정보 상세 조회 및 수정","공개·비공개 상태 관리","수집 데이터 검토와 출처 확인"],note:"기존 축제 등록·수정 API는 관리자 인증이 필요합니다. 목록·검토 화면과 인증 연결을 준비 중입니다."},
 "members": {group:"서비스관리",title:"회원 관리",description:"운영에 필요한 회원 정보와 계정 상태를 관리하는 화면입니다.",fields:["회원 검색과 계정 상태 조회","활성·정지·탈퇴 상태 확인","계정 정지·해제와 사유 기록","처리 이력 확인"],note:"관리자용 회원 조회·조치 API 연결이 필요합니다."},
 "companions": {group:"서비스관리",title:"동행 모집글 관리",description:"축제별 동행 모집글과 모집 상태를 관리하는 화면입니다.",fields:["축제·작성자·모집 상태로 검색","모집글 상세 내용 확인","관련 신고 확인","운영 조치와 처리 사유 기록"],note:"운영자용 모집글 조회·조치 API 연결이 필요합니다."},
 "reports": {group:"서비스관리",title:"신고 관리",description:"접수된 신고를 검토하고 처리 결과를 관리하는 화면입니다.",fields:["접수·검토 중·처리 완료 상태 조회","신고 대상과 신고 사유 확인","권한에 따른 조치 및 기각","처리 사유와 이력 기록"],note:"기존 신고 검토 API는 운영자·관리자 인증이 필요합니다. 시연 계정은 실제 신고 데이터 조회 권한을 발급하지 않습니다."},
};
export type ManagementSection = keyof typeof pages;
export function ManagementPage({section}:{section:ManagementSection}) {
 const page=pages[section];
 return <div className="space-y-6"><Link href="/admin" className="inline-flex items-center gap-2 text-xs font-bold text-slate-500"><ArrowLeft size={15}/>운영 대시보드</Link><div><p className="text-xs font-black text-rose-500">{page.group}</p><h1 className="mt-2 text-3xl font-black">{page.title}</h1><p className="mt-3 text-sm leading-6 text-slate-500">{page.description}</p></div><section className="rounded-2xl border border-amber-200 bg-amber-50 p-5"><div className="flex items-center gap-2 font-bold text-amber-900"><Link2Off size={18}/>API 연결 준비 중</div><p className="mt-2 text-sm leading-6 text-amber-800">{page.note}</p></section><section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"><h2 className="font-black">관리 항목</h2><ul className="mt-4 divide-y divide-slate-100">{page.fields.map(field=><li key={field} className="flex items-center gap-3 py-4 text-sm text-slate-600"><CheckCircle2 size={17} className="shrink-0 text-slate-300"/>{field}<span className="ml-auto shrink-0 rounded-full bg-slate-100 px-2 py-1 text-[10px] text-slate-500">준비 중</span></li>)}</ul><p className="mt-4 text-xs text-slate-400">아직 운영 데이터를 조회하거나 변경하지 않습니다.</p></section></div>;
}
