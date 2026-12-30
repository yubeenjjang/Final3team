"use client";

import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";

/** 채운 칸을 스치기만 해도 풀리지 않게 한 번 더 묻는다. 처음 초점은 "그대로 두기"에 둔다. */
export function UncheckSheet({ label, onKeep, onUncheck }: { label: string; onKeep: () => void; onUncheck: () => void }) {
  const keepRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const before = document.activeElement;
    keepRef.current?.focus();
    return () => {
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-ink/40" onClick={onKeep}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="uncheck-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === "Escape") onKeep();
        }}
        className="w-full max-w-md space-y-4 rounded-t-[24px] bg-surface px-[18px] pb-[calc(22px+env(safe-area-inset-bottom))] pt-5 shadow-shell"
      >
        <div className="space-y-1">
          <h2 id="uncheck-title" className="text-lg font-black text-ink">이 칸의 체크를 풀까요?</h2>
          <p className="break-keep text-sm text-muted">{label}</p>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <button type="button" onClick={onUncheck} className="min-h-12 rounded-chip border border-line-strong px-4 text-sm font-extrabold text-ink">
            체크 풀기
          </button>
          <button ref={keepRef} type="button" onClick={onKeep} className="min-h-12 rounded-chip bg-brand px-4 text-sm font-extrabold text-surface">
            그대로 두기
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
