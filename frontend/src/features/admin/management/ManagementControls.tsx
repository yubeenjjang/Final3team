"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useSyncExternalStore } from "react";
import { getAuthUser, getAuthUserServerSnapshot, subscribeAuth } from "@/lib/api/auth";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { ApiError, apiGet, type ApiRequestOptions } from "@/lib/api/client";

export const inputClass = "min-h-10 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm";
export const buttonClass = "min-h-10 rounded-lg bg-rose-600 px-4 py-2 text-sm font-bold text-white hover:bg-rose-700 disabled:opacity-50";
export const secondaryButton = "min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-bold hover:bg-slate-50 disabled:opacity-50";
export const panelClass = "space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm";

export function ManagementScreen({ title, children }: { title: string; children: ReactNode }) {
  const user = useSyncExternalStore(subscribeAuth, getAuthUser, getAuthUserServerSnapshot);
  return (
    <div className="space-y-5">
      {user?.role !== "operator" && (
        <Link href="/admin" className="inline-flex items-center gap-2 text-sm font-bold text-slate-600">
          <ArrowLeft size={16} /> 운영 대시보드
        </Link>
      )}
      <h1 className="text-3xl font-black">{title}</h1>
      {children}
    </div>
  );
}

type Result<T> = { data: T; error?: never } | { data?: never; error: string };
type Query = ApiRequestOptions["query"];

export function useAdminResource<T>(path: string | null, query?: Query, refreshMs?: number) {
  const [revision, setRevision] = useState(0);
  const [response, setResponse] = useState<{ key: string; result: Result<T> }>();
  const queryKey = JSON.stringify(query ?? {});
  const key = JSON.stringify([path, queryKey, revision]);

  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    const requestPath = path;
    let timer: number | undefined;
    async function request() {
      try {
        const data = await apiGet<T>(requestPath, { query: JSON.parse(queryKey), signal: controller.signal });
        if (!controller.signal.aborted) setResponse({ key, result: { data } });
      } catch (cause) {
        if (!controller.signal.aborted) setResponse({ key, result: { error: errorMessage(cause) } });
      } finally {
        if (refreshMs && !controller.signal.aborted) timer = window.setTimeout(() => void request(), refreshMs);
      }
    }
    void request();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [path, queryKey, key, refreshMs]);

  return {
    result: response?.key === key ? response.result : undefined,
    reload: () => setRevision(previous => previous + 1),
  };
}

export function errorMessage(cause: unknown) {
  if (cause instanceof ApiError) {
    if (cause.status === 401 || cause.status === 403) return "이 작업에 필요한 권한이 있는 계정으로 로그인해 주세요.";
    return cause.message;
  }
  return "요청을 완료하지 못했습니다. 잠시 후 다시 시도해 주세요.";
}

export function ResourceView<T>({
  result, reload, children,
}: {
  result: Result<T> | undefined; reload: () => void; children: (data: T) => ReactNode;
}) {
  if (!result) return <p role="status" className="text-sm text-slate-600">불러오는 중…</p>;
  if (result.error !== undefined) return (
    <div className="space-y-2">
      <p role="alert" className="text-sm text-rose-700">{result.error}</p>
      <button type="button" className={secondaryButton} onClick={reload}>다시 시도</button>
    </div>
  );
  return children(result.data);
}

export function Pagination({ page, hasNext, onChange }: {
  page: number; hasNext: boolean; onChange: (page: number) => void;
}) {
  return (
    <nav aria-label="목록 페이지" className="flex items-center gap-3 text-sm">
      <button type="button" className={secondaryButton} disabled={page <= 1} onClick={() => onChange(page - 1)}>이전</button>
      <span>{page} 페이지</span>
      <button type="button" className={secondaryButton} disabled={!hasNext} onClick={() => onChange(page + 1)}>다음</button>
    </nav>
  );
}

export function SubmitForm({ children, label, perform, onSuccess, className = "space-y-3" }: {
  children: ReactNode; label: string; perform: (fields: FormData) => Promise<void>;
  onSuccess?: () => void; className?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await perform(fields);
      onSuccess?.();
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className={className}>
      <fieldset disabled={busy} className="space-y-3">
        {children}
        <button type="submit" className={buttonClass}>{busy ? "저장 중…" : label}</button>
      </fieldset>
      {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
    </form>
  );
}

const timeFormat = new Intl.DateTimeFormat("ko-KR", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Seoul",
});

export function displayTime(value: string | null) {
  return value ? timeFormat.format(new Date(value)) : "—";
}

export function SourceLink({ url, children }: { url: string; children: ReactNode }) {
  if (!/^https?:\/\//i.test(url)) return <span>{children}</span>;
  return <a href={url} target="_blank" rel="noreferrer" className="break-all font-semibold text-rose-700 underline">{children}</a>;
}
