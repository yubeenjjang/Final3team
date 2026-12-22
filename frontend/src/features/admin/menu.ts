import { Activity, CalendarDays, FileText, Flag, History, MessagesSquare, Plug, Users } from "lucide-react";

export const ADMIN_REPORTS_PATH = "/admin/reports";

const reportsItem = { href: ADMIN_REPORTS_PATH, label: "신고 관리", description: "접수된 신고의 상세 확인과 처리", icon: Flag };

export const operatorMenu = [{ label: "서비스 관리", items: [reportsItem] }];

export const adminMenu = [
  {
    label: "시스템 운영관리",
    items: [
      { href: "/admin/operations", label: "Auto-Healing 관리", description: "실시간 복구 현황, 모의 시험, 시험 및 복구 기록", icon: Activity },
      { href: "/admin/operations/api-status", label: "API 연동 상태", description: "외부 API 설정과 최근 수집 상태", icon: Plug },
      { href: "/admin/audit-logs", label: "관리자 활동 기록", description: "축제 변경, 신고 처리, 문서 승인 이력 조회", icon: History },
    ],
  },
  {
    label: "서비스 관리",
    items: [
      { href: "/admin/festival-management", label: "축제·행사 관리", description: "축제 조회, 등록·수정, 수집 검토", icon: CalendarDays },
      { href: "/admin/members", label: "회원 관리", description: "회원 검색과 계정 상태 조회", icon: Users },
      { href: "/admin/companions", label: "동행 모집글 관리", description: "모집글 검색과 공개·모집 상태 확인", icon: MessagesSquare },
      reportsItem,
      { href: "/admin/rag-documents", label: "RAG 문서 관리", description: "문서 출처와 청크 검토 및 승인", icon: FileText },
    ],
  },
];
