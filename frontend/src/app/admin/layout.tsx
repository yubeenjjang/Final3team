"use client";

import { usePathname } from "next/navigation";
import { AdminShell } from "@/features/admin/components/AdminShell";
import { RequireAdmin } from "@/features/admin/components/RequireAdmin";

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/admin";
  if (pathname === "/admin/login") return children;
  return <RequireAdmin><AdminShell>{children}</AdminShell></RequireAdmin>;
}
