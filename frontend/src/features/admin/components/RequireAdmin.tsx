"use client";

import { useEffect, useSyncExternalStore } from "react";
import { getDevAdminSession } from "@/features/admin/devSession";
import { usePathname, useRouter } from "next/navigation";
import { ADMIN_REPORTS_PATH } from "@/features/admin/menu";
import { getAuthUser, getAuthUserServerSnapshot, subscribeAuth } from "@/lib/api/auth";

export function RequireAdmin({ children, demoEnabled }: { children: React.ReactNode; demoEnabled: boolean }) {
  const router = useRouter();
  const pathname = usePathname();
  const demo = useSyncExternalStore(() => () => {}, () => getDevAdminSession(demoEnabled), () => false);
  const user = useSyncExternalStore(subscribeAuth, getAuthUser, getAuthUserServerSnapshot);

  const operatorRedirect = !demo && user?.role === "operator" && pathname !== ADMIN_REPORTS_PATH;

  useEffect(() => {
    const isDemo = getDevAdminSession(demoEnabled);
    // The first hydrated render can still have the server's empty snapshot.
    if (!getAuthUser() && !isDemo) router.replace("/admin/login");
    else if (operatorRedirect) router.replace(ADMIN_REPORTS_PATH);
  }, [router, user, demoEnabled, operatorRedirect]);

  if (demo) return children;
  if (operatorRedirect) return null;
  if (!user) {
    return <div className="grid min-h-dvh place-items-center bg-admin-loading text-sm font-semibold text-slate-500">관리자 세션을 확인하고 있어요…</div>;
  }
  if (user.role !== "admin" && user.role !== "operator") {
    return (
      <main className="grid min-h-dvh place-items-center bg-admin-loading p-6 text-center">
        <div className="max-w-md rounded-3xl border border-slate-200 bg-white p-8 shadow-sm">
          <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-rose-50 text-rose-500">!</div>
          <h1 className="mt-4 text-xl font-black text-slate-900">관리자 권한이 필요합니다</h1>
          <p className="mt-2 text-sm leading-6 text-slate-500">이 계정은 관리자 대시보드에 접근할 수 없어요. 관리자 계정으로 로그인해 주세요.</p>
          <a className="mt-6 inline-flex rounded-xl bg-rose-500 px-5 py-3 text-sm font-bold text-white" href="/admin/login">관리자 로그인으로 이동</a>
        </div>
      </main>
    );
  }
  return children;
}
