"use client";

import { useSyncExternalStore } from "react";
import { usePathname } from "next/navigation";
import { AdminShell } from "@/features/admin/components/AdminShell";
import { RequireAdmin } from "@/features/admin/components/RequireAdmin";
import { getDevAdminSession } from "@/features/admin/devSession";

const subscribe = () => () => {};
const serverSnapshot = () => false;

export function AdminLayoutClient({ children, demoEnabled }: { children: React.ReactNode; demoEnabled: boolean }) {
  const pathname = usePathname() ?? "/admin";
  const demo = useSyncExternalStore(subscribe, () => getDevAdminSession(demoEnabled), serverSnapshot);
  if (pathname === "/admin/login") return children;
  return <RequireAdmin demoEnabled={demoEnabled}><AdminShell demo={demo}>{children}</AdminShell></RequireAdmin>;
}
