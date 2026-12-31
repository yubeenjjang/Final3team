"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import { BottomNav } from "./BottomNav";
import { Header } from "./Header";
import { AssistantLauncher } from "./AssistantLauncher";

export interface AppShellProps {
  children: ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const pathname = usePathname() ?? "/";
  const immersive =
    pathname.startsWith("/admin") ||
    pathname.startsWith("/auth/") ||
    pathname === "/onboarding" ||
    pathname.startsWith("/onboarding/") ||
    pathname === "/recommendations" ||
    pathname === "/assistant";
  const isChatRoom = /^\/chats\/[^/]+/.test(pathname);
  const isAdmin = pathname.startsWith("/admin");
  const placesAssistantInHeader = /^\/companions\/[^/]+\/?$/.test(pathname)
    || /^\/routes\/return\/?$/.test(pathname);

  return (
    <div
      data-testid="app-shell"
      data-theme="light"
      className="min-h-dvh w-full bg-canvas text-ink"
    >
      <div className={`app-shell-frame relative mx-auto flex min-h-dvh flex-col overflow-x-clip bg-surface ${isAdmin ? "admin-app-frame" : ""}`}>
        {immersive ? null : <Header showMobileAssistant={placesAssistantInHeader} />}
        <main className={immersive ? "min-w-0 flex-1" : "app-main flex-1"}>{children}</main>
        {isChatRoom || isAdmin ? null : (
          <AssistantLauncher placement={placesAssistantInHeader ? "desktop" : "floating"} />
        )}
        {immersive ? null : <BottomNav />}
      </div>
    </div>
  );
}
