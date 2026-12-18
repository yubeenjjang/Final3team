"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const tabs = [
  { path: "/admin/operations", label: "실시간 복구 현황" },
  { path: "/admin/operations/simulation", label: "모의 시험" },
  { path: "/admin/operations/incidents", label: "시험 및 복구 기록" },
];

export function HealingTabs() {
  const pathname = usePathname();
  if (pathname === "/admin/operations/api-status") return null;
  return (
    <div>
      {pathname === "/admin/operations" && <header className="mb-3">
        <p className="text-xs font-extrabold tracking-widest text-rose-600">OPERATIONS CENTER</p>
        <h1 className="mt-1 text-2xl font-black tracking-tight text-slate-950 sm:text-3xl">Auto-Healing 관제 센터</h1>
        <p className="mt-1 text-sm text-slate-600">AI Agent 기반 장애 감지 · 진단 · 복구 자동화</p>
      </header>}
      <nav aria-label="Auto-Healing 관리" className="flex flex-wrap gap-2 border-b border-slate-200 pb-3">
        {tabs.map(({ path, label }) => (
          <Link key={path} href={path} aria-current={pathname === path ? "page" : undefined}
            className={`rounded-lg px-4 py-2 text-sm font-bold ${pathname === path ? "bg-rose-600 text-white" : "bg-white text-slate-700 hover:bg-slate-100"}`}>
            {label}
          </Link>
        ))}
      </nav>
    </div>
  );
}
