"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { getFestivalDetail } from "../detail/api";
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

/** 보고 있는 축제 화면의 축제 ID와, 그 화면이 이미 현장 모드인지 */
function viewedFestival(pathname: string): { id: string | null; live: boolean } {
  const match = pathname.match(/^\/festivals\/(fst_[A-Za-z0-9]+)(\/live)?(?:\/|$)/);
  return { id: match?.[1] ?? null, live: Boolean(match?.[2]) };
}

const pillClass =
  "flex min-h-9 items-center gap-1.5 whitespace-nowrap rounded-chip bg-brand-soft px-3 text-xs font-black text-ink transition-colors hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/**
 * 앱 머리(채팅 아이콘 옆)의 "● 현장" 알약. 로그인한 사람에게만 보인다. 위치(GPS)는 쓰지 않는다.
 * - 진행 중인 축제의 화면을 보고 있으면 그 축제의 현장 모드로 간다.
 * - 그 밖의 화면에서는 진행 중인 내 축제(A92)로 간다. 하나면 바로, 둘 이상이면 고르기 창이 올라온다.
 * - 이미 현장 모드이면 다른 내 축제로 옮길 수 있게 고르기 창을 연다.
 */
export function OnsitePill({ userId }: { userId: string }) {
  const pathname = usePathname() ?? "/";
  const [state, setState] = useState<{ userId: string; items: OnsiteFestival[] }>({ userId: "", items: [] });
  const { id: viewedId, live } = viewedFestival(pathname);
  const [viewed, setViewed] = useState<{ id: string; ongoingName: string | null } | null>(null);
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
    if (!viewedId) return;
    const controller = new AbortController();
    getFestivalDetail(viewedId, controller.signal)
      .then((detail) => setViewed({ id: viewedId, ongoingName: detail.event_status === "ongoing" ? detail.name : null }))
      .catch(() => {
        if (!controller.signal.aborted) setViewed({ id: viewedId, ongoingName: null });
      });
    return () => controller.abort();
  }, [viewedId]);

  useEffect(() => {
    if (open) firstItemRef.current?.focus();
  }, [open]);

  const items = state.userId === userId ? state.items : [];
  // 보고 있는 축제가 진행 중인지 알기 전에는 엉뚱한 축제로 보내지 않게 숨겨 둔다.
  if (viewedId && viewed?.id !== viewedId) return null;
  const here = viewedId && viewed?.ongoingName ? { festival_id: viewedId, name: viewed.ongoingName } : null;
  const canSwitch = live && items.some((item) => item.festival_id !== viewedId);
  const target = here && !canSwitch ? here : !here && items.length === 1 ? items[0] : null;
  if (!target && items.length === 0) return null;

  const dot = <span className="h-[7px] w-[7px] rounded-full bg-brand ring-[3px] ring-brand/25" aria-hidden="true" />;

  if (target) {
    return (
      <Link href={liveHref(target.festival_id)} aria-label={`현장 모드: ${target.name}`} className={pillClass}>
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
        현장{items.length > 1 ? ` ${items.length}` : ""}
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
