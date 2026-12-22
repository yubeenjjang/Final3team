"use client";

import Link from "next/link";
import { BrandLogo } from "@/components/BrandLogo";
import { useRouter } from "next/navigation";
import { ArrowLeft, LockKeyhole, Mail, ShieldCheck } from "lucide-react";
import { useState, type FormEvent } from "react";
import { ApiError } from "@/lib/api/client";
import { ADMIN_REPORTS_PATH } from "@/features/admin/menu";
import { login } from "@/features/accounts/auth/api";
import { DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD, startDevAdminSession } from "@/features/admin/devSession";
import { AuthInput, PasswordInput, primaryButton } from "@/features/accounts/auth/AuthFields";

export function AdminLogin({ demoEnabled, devEmail = "", devPassword = "" }: { demoEnabled: boolean; devEmail?: string; devPassword?: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      if (demoEnabled && String(data.get("email")).trim() === DEV_ADMIN_EMAIL && String(data.get("password")) === DEV_ADMIN_PASSWORD) {
        startDevAdminSession(demoEnabled);
        router.replace("/admin");
        return;
      }
      const result = await login({ email: String(data.get("email")).trim(), password: String(data.get("password")) });
      if (result.role !== "admin" && result.role !== "operator") {
        setError("운영자 또는 관리자 권한이 없는 계정입니다.");
        return;
      }
      router.replace(result.role === "operator" ? ADMIN_REPORTS_PATH : "/admin");
    } catch (cause) {
      setError(cause instanceof ApiError && cause.status === 401 ? "이메일 또는 비밀번호를 확인해 주세요." : "로그인할 수 없습니다. 서버 연결과 계정 권한을 확인해 주세요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-dvh bg-admin-navy lg:grid-cols-[1.1fr_.9fr]">
      <section className="relative hidden overflow-hidden p-12 text-white lg:flex lg:flex-col lg:justify-between xl:p-20">
        <div className="absolute -left-40 -top-40 h-[560px] w-[560px] rounded-full bg-rose-500/15 blur-3xl" />
        <Link href="/" className="relative inline-flex w-fit items-center gap-3"><span className="px-5 py-3"><BrandLogo priority className="h-auto w-[180px] brightness-0 invert" /></span></Link>
        <div className="relative max-w-2xl"><div className="mb-5 inline-flex items-center gap-2 rounded-full border border-rose-300/25 bg-rose-300/10 px-4 py-2 text-xs font-bold text-rose-200"><ShieldCheck size={15} /> 관리자 전용</div><h1 className="text-5xl font-black leading-[1.15] tracking-tight xl:text-6xl">운영을 살피고,<br /><span className="text-rose-400">문제를 복구합니다.</span></h1><p className="mt-6 max-w-lg text-base leading-7 text-slate-300">Auto-Healing 흐름과 운영 현황을 확인하는 놀다가 관리자 콘솔입니다.</p></div>
        <p className="relative text-xs font-medium text-slate-500">접근 권한은 기존 놀다가 계정 역할로 확인합니다.</p>
      </section>
      <section className="flex min-h-dvh items-center justify-center bg-white px-5 py-10">
        <div className="w-full max-w-[420px]">
          <Link href="/" className="inline-flex items-center gap-2 text-sm font-bold text-slate-500 hover:text-slate-900"><ArrowLeft size={17} />서비스로 돌아가기</Link>
          <div className="mt-10 flex h-14 w-14 items-center justify-center rounded-2xl bg-rose-50 text-rose-500"><LockKeyhole size={25} /></div>
          <p className="mt-7 text-xs font-black uppercase tracking-[.18em] text-rose-500">Admin sign in</p>
          <h2 className="mt-2 text-3xl font-black tracking-tight text-slate-900">관리자 로그인</h2>
          <p className="mt-2 text-sm leading-6 text-slate-500">일반 사용자 로그인과 분리된 관리자 진입 화면입니다.</p>
          <form onSubmit={submit} className="mt-8 space-y-4">
            {demoEnabled && <div className="rounded-xl bg-amber-50 p-4 text-sm leading-6 text-amber-900"><p className="font-bold">로컬 시연 계정</p><p>아이디와 비밀번호가 자동 입력되어 있습니다. 아래 버튼을 누르면 시연 콘솔로 이동합니다.</p></div>}
            <AuthInput icon={Mail} name="email" type="email" autoComplete="username" defaultValue={devEmail} placeholder="관리자 이메일" aria-label="관리자 이메일" required />
            <PasswordInput name="password" autoComplete="current-password" defaultValue={devPassword} placeholder="비밀번호" aria-label="비밀번호" required />
            {error ? <p role="alert" className="rounded-xl bg-rose-50 px-4 py-3 text-sm font-semibold leading-5 text-rose-700">{error}</p> : null}
            <button type="submit" disabled={busy} className={`${primaryButton} !mt-6 !rounded-xl !text-base`}>{busy ? "확인 중…" : "관리자 콘솔 로그인"}</button>
          </form>
          <p className="mt-6 text-center text-xs leading-5 text-slate-400">관리자 권한은 서버에서 발급된 계정 역할로 확인합니다.<br />화면에서 권한을 선택하거나 변경할 수 없습니다.</p>
        </div>
      </section>
    </div>
  );
}
