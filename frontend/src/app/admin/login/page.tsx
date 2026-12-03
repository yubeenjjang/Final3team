import { AdminLogin } from "@/features/admin/components/AdminLogin";
import { DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD } from "@/features/admin/devSession";
import { connection } from "next/server";

export default async function AdminLoginPage() {
  await connection();
  const demoEnabled = process.env.APP_ENV === "local" || process.env.NODE_ENV === "development";
  return (
    <AdminLogin
      demoEnabled={demoEnabled}
      devEmail={demoEnabled ? DEV_ADMIN_EMAIL : ""}
      devPassword={demoEnabled ? DEV_ADMIN_PASSWORD : ""}
    />
  );
}
