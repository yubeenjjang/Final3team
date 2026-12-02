import { AdminLogin } from "@/features/admin/components/AdminLogin";
import { DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD } from "@/features/admin/devSession";

export default function AdminLoginPage() {
  const devOnlyCredentials = process.env.NODE_ENV === "development";
  return (
    <AdminLogin
      devEmail={devOnlyCredentials ? DEV_ADMIN_EMAIL : ""}
      devPassword={devOnlyCredentials ? DEV_ADMIN_PASSWORD : ""}
    />
  );
}
