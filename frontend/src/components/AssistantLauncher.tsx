"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Bot, Sparkles } from "lucide-react";

type AssistantPlacement = "floating" | "desktop" | "header";

export function AssistantLauncher({ placement = "floating" }: { placement?: AssistantPlacement }) {
  const pathname = usePathname() ?? "/";

  if (pathname === "/assistant" || pathname === "/auth/login" || pathname === "/auth/signup") {
    return null;
  }

  const isCompanions = /^\/companions(\/|$)/.test(pathname);
  const hasCompetingActions =
    pathname === "/recommendations" || /^\/onboarding(\/|$)/.test(pathname) || isCompanions;

  const festivalId = pathname.match(
    /^\/festivals\/(fst_[A-Za-z0-9]+)\/?$/
  )?.[1];

  const assistantHref = festivalId
    ? `/assistant?festival_id=${encodeURIComponent(festivalId)}`
    : "/assistant";

  const positionClass = placement === "header"
    ? "relative grid h-11 w-11 shrink-0 md:hidden"
    : `assistant-launcher ${hasCompetingActions ? "assistant-launcher-in-flow" : ""} ${isCompanions ? "assistant-launcher-above-nav" : ""} fixed z-40 h-14 w-14 ${placement === "desktop" ? "hidden md:grid" : "grid"}`;

  return (
    <Link
      href={assistantHref}
      aria-label="AI 챗봇 열기"
      className={`${positionClass} group place-items-center rounded-full border-2 border-surface bg-ink text-surface shadow-[0_10px_28px_rgba(52,53,54,0.32)] transition-transform hover:-translate-y-1 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-ink/35`}
    >
      <Bot className="h-7 w-7" strokeWidth={2.2} aria-hidden="true" />
      <Sparkles
        className="absolute -right-1 -top-1 h-5 w-5 rounded-full bg-ink p-0.5 text-surface ring-2 ring-surface"
        strokeWidth={2.4}
        aria-hidden="true"
      />
      <span className="pointer-events-none absolute right-full mr-2 hidden whitespace-nowrap rounded-chip bg-ink px-3 py-1.5 text-xs font-bold text-surface shadow-card group-hover:block md:group-focus-visible:block">
        AI에게 물어보기
      </span>
    </Link>
  );
}
