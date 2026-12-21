"use client";

import { useSyncExternalStore } from "react";
import Link from "next/link";
import { BrandLogo } from "@/components/BrandLogo";
import { usePathname, useRouter } from "next/navigation";
import { ArrowUpRight, LogOut, ShieldCheck, LayoutDashboard } from "lucide-react";
import { adminMenu, ADMIN_REPORTS_PATH, operatorMenu } from "@/features/admin/menu";
import { logout } from "@/features/accounts/auth/api";
import { clearDevAdminSession } from "@/features/admin/devSession";
import { getAuthUser, getAuthUserServerSnapshot, subscribeAuth } from "@/lib/api/auth";

const navGroups = [{ label: "", items: [{ href: "/admin", label: "운영 대시보드", icon: LayoutDashboard }] }, ...adminMenu];

const menuPaths = navGroups.flatMap(({ items }) => items.map(({ href }) => href))
  .sort((a, b) => b.length - a.length);

export function AdminShell({ children, demo }: { children: React.ReactNode; demo: boolean }) {
  const pathname = usePathname() ?? "/admin";
  const user = useSyncExternalStore(subscribeAuth, getAuthUser, getAuthUserServerSnapshot);
  const isOperator = !demo && user?.role === "operator";
  const groups = isOperator ? operatorMenu : navGroups;
  const activeHref = menuPaths.find(
    (href) => pathname === href || (href !== "/admin" && pathname.startsWith(`${href}/`)),
  );
  const router = useRouter();

  async function signOut() {
    clearDevAdminSession();
    try { await logout(); } catch { /* 세션은 로그아웃 함수에서 먼저 정리됩니다. */ }
    router.replace("/admin/login");
  }

  return (
    <div className="min-h-dvh bg-admin-canvas text-slate-900 md:flex">
      <aside className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-admin-navy text-white md:sticky md:top-0 md:h-dvh md:w-[258px] md:self-start md:border-b-0 md:border-r md:border-slate-800">
        <Link href={isOperator ? ADMIN_REPORTS_PATH : "/admin"} className="flex h-[76px] shrink-0 items-center gap-3 border-b border-white/10 px-6">
          <span className="px-3 py-2"><BrandLogo className="h-auto w-[105px] brightness-0 invert" /></span>
          <span><span className="text-[10px] font-bold uppercase tracking-[.2em] text-slate-400">Admin Console</span></span>
        </Link>
        <div className="flex shrink-0 items-center gap-2 px-6 py-5 text-xs font-semibold text-emerald-300"><ShieldCheck size={15} /> {demo ? "로컬 시연 세션" : "관리자 세션으로 접속"}</div>
        <nav aria-label="관리자 메뉴" className="min-h-0 space-y-5 px-3 pb-5 md:flex-1 md:overflow-y-auto">
          {groups.map(group => <div key={group.label || "overview"}>
            {group.label && <h2 className="mb-2 px-3 text-[11px] font-extrabold tracking-wider text-slate-500">{group.label}</h2>}
            <div className="grid grid-cols-2 gap-1 sm:grid-cols-3 md:grid-cols-1">
              {group.items.map(({ href, label, icon: Icon }) => {
                const active = href === activeHref;
                return (
                  <Link key={href} href={href} aria-current={active ? "page" : undefined}
                    className={`flex min-h-10 items-center gap-3 rounded-xl px-3 py-2 text-xs font-bold transition ${active ? "bg-rose-500 text-white shadow-lg shadow-rose-950/25" : "text-slate-300 hover:bg-white/5 hover:text-white"}`}>
                    <Icon size={17} className="shrink-0" />{label}
                  </Link>
                );
              })}
            </div>
          </div>)}
        </nav>
        <div role="group" aria-label="관리자 세션 메뉴" className="mt-auto grid shrink-0 grid-cols-2 gap-2 border-t border-white/10 p-4">
          <Link
            href="/"
            className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-xl border border-white/15 bg-white/5 px-2 text-xs font-bold text-slate-100 hover:bg-white/10"
          >
            <ArrowUpRight size={15} aria-hidden="true" />
            놀다가 홈
          </Link>
          <button
            type="button"
            onClick={() => void signOut()}
            className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-xl border border-white/15 bg-white/5 px-2 text-xs font-bold text-slate-100 hover:bg-white/10"
          >
            <LogOut size={15} aria-hidden="true" />
            로그아웃
          </button>
        </div>
      </aside>
      <div className="min-w-0 flex-1">
        <header className="flex min-h-[76px] items-center justify-between border-b border-slate-200 bg-white px-5 md:px-8">
          <div><p className="text-[11px] font-black uppercase tracking-[.16em] text-rose-500">Operations Center</p><p className="mt-1 text-sm font-bold text-slate-700">놀다가 플랫폼 운영 콘솔</p></div>
          <div className="flex items-center gap-2">
            {demo && <div className="rounded-full border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-bold text-amber-800">로컬 시연</div>}
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1500px] p-4 md:p-8">{children}</main>
      </div>
    </div>
  );
}
