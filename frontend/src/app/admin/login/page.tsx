import { AdminLogin } from "@/features/admin/components/AdminLogin";
import { DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD } from "@/features/admin/devSession";
import { connection } from "next/server";

export default async function AdminLoginPage() {
  await connection();
  const localEmail = process.env.APP_ENV === "local" ? process.env.ADMIN_DEV_LOGIN_EMAIL ?? "" : "";
  const demoEnabled = !localEmail && (process.env.APP_ENV === "local" || process.env.NODE_ENV === "development");
  return (
    <AdminLogin
      demoEnabled={demoEnabled}
      devEmail={localEmail || (demoEnabled ? DEV_ADMIN_EMAIL : "")}
      devPassword={demoEnabled ? DEV_ADMIN_PASSWORD : ""}
    />
  );
}
