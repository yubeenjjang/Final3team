"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { ApiError, apiPost } from "@/lib/api/client";
import { REPORT_REASONS, type ReportReason } from "./reasons";

interface ReportDialogProps {
  targetType: "companion_post" | "chat_message";
  targetId: string;
  onClose: () => void;
}

export function ReportDialog({ targetType, targetId, onClose }: ReportDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const active = useRef<AbortController | null>(null);
  const titleId = useId();
  const [reason, setReason] = useState<ReportReason | "">("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const title = targetType === "companion_post" ? "모집글 신고" : "메시지 신고";

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => {
      active.current?.abort();
      element?.close();
    };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reason || active.current || notice) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    try {
      await apiPost<{ report_id: string }>("/reports", {
        target_type: targetType,
        target_id: targetId,
        reason,
      }, { signal: controller.signal });
      if (!controller.signal.aborted) setNotice("신고가 접수되었습니다.");
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 409) {
        setNotice("오늘 이미 이 대상을 신고했습니다.");
      } else {
        setError("신고를 접수하지 못했습니다. 잠시 후 다시 시도해 주세요.");
      }
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
      className="m-auto w-[calc(100%-2rem)] max-w-sm rounded-card border border-line-light bg-surface p-5 text-ink shadow-lg backdrop:bg-black/40"
    >
      <form onSubmit={submit} className="space-y-4">
        <h2 id={titleId} className="text-base font-extrabold">{title}</h2>
        {notice ? <p role="status" className="text-sm">{notice}</p> : (
          <label className="grid gap-2 text-sm font-semibold">
            신고 사유
            <select
              required
              value={reason}
              disabled={busy}
              onChange={(event) => setReason(event.target.value as ReportReason | "")}
              className="rounded-xl border border-line-light bg-surface p-2.5"
            >
              <option value="" disabled>사유를 선택해 주세요</option>
              {Object.entries(REPORT_REASONS).map(([value, label]) =>
                <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
        )}
        {error && <p role="alert" className="text-sm text-brand">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} disabled={busy}
            className="rounded-chip border border-line-light px-4 py-2 text-sm font-semibold">
            {notice ? "확인" : "취소"}
          </button>
          {!notice && <button type="submit" disabled={!reason || busy}
            className="rounded-chip bg-brand px-4 py-2 text-sm font-bold text-white disabled:opacity-50">
            {busy ? "접수 중…" : "신고 접수"}
          </button>}
        </div>
      </form>
    </dialog>
  );
}
