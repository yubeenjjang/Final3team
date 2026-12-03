import { connection } from "next/server";
import { AdminLayoutClient } from "@/features/admin/components/AdminLayoutClient";

export default async function AdminLayout({ children }: { children: React.ReactNode }) {
  await connection();
  const demoEnabled = process.env.APP_ENV === "local" || process.env.NODE_ENV === "development";
  return <AdminLayoutClient demoEnabled={demoEnabled}>{children}</AdminLayoutClient>;
}
