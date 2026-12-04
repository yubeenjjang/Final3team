"use client";

import Link from "next/link";
import { BrandLogo } from "@/components/BrandLogo";
import { usePathname, useRouter } from "next/navigation";
import { Activity, AlertTriangle, ArrowUpRight, LogOut, ShieldCheck, LayoutDashboard, Cable, History, CalendarDays, Users, MessagesSquare, Flag } from "lucide-react";
import { logout } from "@/features/accounts/auth/api";
import { clearDevAdminSession } from "@/features/admin/devSession";

const navGroups = [
  { label: "", items: [{ href: "/admin", label: "운영 대시보드", icon: LayoutDashboard }] },
  { label: "운영관리", items: [
    { href: "/admin/operations", label: "Auto-Healing 모의 시험", icon: Activity },
    { href: "/admin/operations/incidents", label: "로컬 시험 기록", icon: AlertTriangle },
    { href: "/admin/api-management", label: "외부 API 현황", icon: Cable },
    { href: "/admin/audit-logs", label: "관리자 활동 기록", icon: History },
  ] },
  { label: "서비스관리", items: [
    { href: "/admin/festival-management", label: "축제·행사 관리", icon: CalendarDays },
    { href: "/admin/members", label: "회원 관리", icon: Users },
    { href: "/admin/companions", label: "동행 모집글 관리", icon: MessagesSquare },
    { href: "/admin/reports", label: "신고 관리", icon: Flag },
  ] },
];

export function AdminShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/admin/operations";
  const router = useRouter();

  async function signOut() {
    clearDevAdminSession();
    try { await logout(); } catch { /* 세션은 로그아웃 함수에서 먼저 정리됩니다. */ }
    router.replace("/admin/login");
  }

  return (
    <div className="min-h-dvh bg-admin-canvas text-slate-900 md:flex">
      <aside className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-admin-navy text-white md:min-h-dvh md:w-[258px] md:border-b-0 md:border-r md:border-slate-800">
        <Link href="/admin" className="flex h-[76px] items-center gap-3 border-b border-white/10 px-6">
          <span className="px-3 py-2"><BrandLogo className="h-auto w-[105px] brightness-0 invert" /></span>
          <span><span className="text-[10px] font-bold uppercase tracking-[.2em] text-slate-400">Admin Console</span></span>
        </Link>
        <div className="flex items-center gap-2 px-6 py-5 text-xs font-semibold text-emerald-300"><ShieldCheck size={15} /> 관리자 세션으로 접속</div>
        <nav aria-label="관리자 메뉴" className="space-y-5 px-3 pb-5">
          {navGroups.map(group => <div key={group.label || "overview"}>
            {group.label && <h2 className="mb-2 px-3 text-[11px] font-extrabold tracking-wider text-slate-500">{group.label}</h2>}
            <div className="grid grid-cols-2 gap-1 sm:grid-cols-3 md:grid-cols-1">
              {group.items.map(({href,label,icon:Icon}) => <Link key={href} href={href} aria-current={pathname === href ? "page" : undefined} className={`flex min-h-10 items-center gap-3 rounded-xl px-3 py-2 text-xs font-bold transition ${pathname === href ? "bg-rose-500 text-white shadow-lg shadow-rose-950/25" : "text-slate-300 hover:bg-white/5 hover:text-white"}`}><Icon size={17} className="shrink-0"/>{label}</Link>)}
            </div>
          </div>)}
        </nav>
        <div className="mt-auto hidden border-t border-white/10 p-4 md:block">
          <Link href="/" className="flex items-center justify-between rounded-xl px-3 py-3 text-xs font-semibold text-slate-300 hover:bg-white/5">서비스로 돌아가기<ArrowUpRight size={15} /></Link>
          <button type="button" onClick={() => void signOut()} className="mt-1 flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left text-xs font-bold text-slate-300 hover:bg-white/5"><LogOut size={16} />로그아웃</button>
        </div>
      </aside>
      <div className="min-w-0 flex-1">
        <header className="flex min-h-[76px] items-center justify-between border-b border-slate-200 bg-white px-5 md:px-8">
          <div><p className="text-[11px] font-black uppercase tracking-[.16em] text-rose-500">Operations Center</p><p className="mt-1 text-sm font-bold text-slate-700">놀다가 플랫폼 운영 콘솔</p></div>
          <div className="flex items-center gap-2">
            <div className="hidden items-center gap-2 rounded-full border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] font-extrabold text-amber-700 sm:flex"><span className="h-2 w-2 rounded-full bg-amber-500" />데모 모드</div>
            <button type="button" onClick={() => void signOut()} className="inline-flex min-h-10 items-center gap-2 rounded-xl border border-slate-200 px-3 text-xs font-bold text-slate-600 hover:bg-slate-50 md:hidden"><LogOut size={15} />로그아웃</button>
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1500px] p-4 md:p-8">{children}</main>
      </div>
    </div>
  );
}
