"use client";

import { usePathname } from "next/navigation";
import { AdminShell } from "@/features/admin/components/AdminShell";
import { RequireAdmin } from "@/features/admin/components/RequireAdmin";

export function AdminLayoutClient({ children, demoEnabled }: { children: React.ReactNode; demoEnabled: boolean }) {
  const pathname = usePathname() ?? "/admin";
  if (pathname === "/admin/login") return children;
  return <RequireAdmin demoEnabled={demoEnabled}><AdminShell>{children}</AdminShell></RequireAdmin>;
}
