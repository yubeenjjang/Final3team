"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const tabs = [
  { path: "/admin/operations", label: "실시간 복구 현황" },
  { path: "/admin/operations/simulation", label: "모의 시험" },
  { path: "/admin/operations/incidents", label: "시험 및 복구 기록" },
  { path: "/admin/operations/api-status", label: "API 연동 상태" },
];

export function HealingTabs() {
  const pathname = usePathname();
  return (
    <nav aria-label="Auto-Healing 관리" className="flex flex-wrap gap-2 border-b border-slate-200 pb-3">
      {tabs.map(({ path, label }) => (
        <Link key={path} href={path} aria-current={pathname === path ? "page" : undefined}
          className={`rounded-lg px-4 py-2 text-sm font-bold ${pathname === path ? "bg-rose-600 text-white" : "bg-white text-slate-700 hover:bg-slate-100"}`}>
          {label}
        </Link>
      ))}
    </nav>
  );
}
