"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { getMyOnsiteFestivals, type OnsiteFestival } from "./api";

const KST_TIME = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit", hour12: false });

/** 고르기 창에 적는 "왜 떴는지" */
export function onsiteReasonText(item: OnsiteFestival): string {
  const parts: string[] = [];
  for (const reason of item.reasons) {
    if (reason === "bingo") parts.push(`빙고 진행 중${item.bingo_done ? ` · ${item.bingo_done}/9칸` : ""}`);
    if (reason === "companion") parts.push(`오늘 동행 약속${item.meet_at ? ` ${KST_TIME.format(new Date(item.meet_at))}` : ""}`);
    if (reason === "favorite") parts.push("찜한 축제");
  }
  return parts.join(" · ");
}

const liveHref = (festivalId: string) => `/festivals/${encodeURIComponent(festivalId)}/live`;

const pillClass =
  "flex min-h-9 items-center gap-1.5 whitespace-nowrap rounded-chip bg-brand-soft px-3 text-xs font-black text-ink transition-colors hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/**
 * 앱 머리(채팅 아이콘 옆)의 "● 현장" 알약. 로그인했고 진행 중인 내 축제가 있을 때만 보인다(A92).
 * 하나면 바로 현장 모드로, 둘 이상이면 아래에서 고르기 창이 올라온다. 위치(GPS)는 쓰지 않는다.
 */
export function OnsitePill({ userId }: { userId: string }) {
  const pathname = usePathname() ?? "/";
  const [state, setState] = useState<{ userId: string; items: OnsiteFestival[] }>({ userId: "", items: [] });
  const [open, setOpen] = useState(false);
  const firstItemRef = useRef<HTMLAnchorElement>(null);

  // 화면을 옮길 때마다 다시 확인한다(빙고를 시작하거나 찜하면 바로 반영).
  useEffect(() => {
    const controller = new AbortController();
    getMyOnsiteFestivals(controller.signal)
      .then((res) => setState({ userId, items: res.items }))
      .catch(() => undefined);
    return () => controller.abort();
  }, [pathname, userId]);

  useEffect(() => {
    if (open) firstItemRef.current?.focus();
  }, [open]);

  const items = state.userId === userId ? state.items : [];
  if (items.length === 0) return null;

  const dot = <span className="h-[7px] w-[7px] rounded-full bg-brand ring-[3px] ring-brand/25" aria-hidden="true" />;

  if (items.length === 1) {
    return (
      <Link href={liveHref(items[0].festival_id)} aria-label={`현장 모드: ${items[0].name}`} className={pillClass}>
        {dot}
        현장
      </Link>
    );
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`현장 모드: 진행 중인 내 축제 ${items.length}곳`}
        className={pillClass}
      >
        {dot}
        현장 {items.length}
      </button>
      {open ? createPortal(
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-ink/40" onClick={() => setOpen(false)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="onsite-sheet-title"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => {
              if (event.key === "Escape") setOpen(false);
            }}
            className="w-full max-w-md space-y-2.5 rounded-t-[24px] bg-surface px-[18px] pb-[calc(22px+env(safe-area-inset-bottom))] pt-3 shadow-shell"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="space-y-1">
                <h2 id="onsite-sheet-title" className="text-lg font-black text-ink">어느 축제에 계세요?</h2>
                <p className="text-xs text-muted">진행 중인 내 축제예요. 고르면 현장 모드가 열려요.</p>
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="닫기"
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-chip text-muted hover:bg-surface-muted"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
            {items.map((item, index) => (
              <Link
                key={item.festival_id}
                ref={index === 0 ? firstItemRef : undefined}
                href={liveHref(item.festival_id)}
                onClick={() => setOpen(false)}
                className="flex min-h-14 items-center justify-between gap-3 rounded-card-lg border border-line-light px-3.5 py-3 text-ink hover:border-brand/40"
              >
                <span className="min-w-0">
                  <span className="block truncate text-sm font-black">{item.name}</span>
                  <span className="mt-0.5 block text-[11px] text-muted">{onsiteReasonText(item)}</span>
                </span>
                <ChevronRight className="h-5 w-5 shrink-0" aria-hidden="true" />
              </Link>
            ))}
            <Link
              href="/festivals/all"
              onClick={() => setOpen(false)}
              className="flex min-h-11 items-center justify-center text-[13px] font-bold text-muted hover:text-brand"
            >
              다른 축제 찾기
            </Link>
          </div>
        </div>,
        document.body, // 앱 머리의 backdrop-blur 안에 두면 고정 위치가 머리 크기에 갇힌다
      ) : null}
    </>
  );
}
