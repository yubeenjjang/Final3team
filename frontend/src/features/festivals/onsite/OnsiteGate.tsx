"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { getFestivalDetail, type FestivalDetail } from "../detail/api";
import { getOnsiteStatus } from "./api";

export interface OnsiteContext {
  festival: FestivalDetail;
  /** 기기 시계가 틀려도 맞는 서버 기준 현재 시각(ms) */
  serverNow: () => number;
}

type State = { kind: "loading" } | { kind: "error" } | { kind: "unavailable" } | { kind: "open"; context: OnsiteContext };

/** 축제가 진행 중일 때만 현장 기능 화면을 연다(A90). */
export function OnsiteGate({ festivalId, title, children }: {
  festivalId: string;
  title: string;
  children: (context: OnsiteContext) => ReactNode;
}) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([getFestivalDetail(festivalId, controller.signal), getOnsiteStatus(festivalId, controller.signal)])
      .then(([festival, status]) => {
        if (!status.onsite_available) {
          setState({ kind: "unavailable" });
          return;
        }
        const offset = status.server_now_ms - performance.now();
        setState({ kind: "open", context: { festival, serverNow: () => offset + performance.now() } });
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ kind: "error" });
      });
    return () => controller.abort();
  }, [festivalId]);

  if (state.kind === "open") return children(state.context);
  if (state.kind === "loading") {
    return <div role="status" aria-label="불러오는 중" className="mx-auto mt-10 h-40 max-w-md animate-pulse rounded-card-lg bg-surface-muted" />;
  }
  return (
    <div className="mx-auto mt-10 max-w-md space-y-4 rounded-card-lg border border-line-light bg-surface p-6 text-center">
      <p className="text-base font-extrabold">
        {state.kind === "error"
          ? `${title} 정보를 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.`
          : `${title}은 축제가 진행 중일 때만 쓸 수 있어요.`}
      </p>
      <Link href={`/festivals/${encodeURIComponent(festivalId)}`} className="inline-flex min-h-11 items-center text-sm font-extrabold text-brand">
        ‹ 축제 상세로
      </Link>
    </div>
  );
}

/** 현장 기능 화면의 머리: 현장 모드로 돌아가기, 제목, 설명 */
export function OnsiteHeading({ festivalId, title, sub }: { festivalId: string; title: string; sub: string }) {
  return (
    <div>
      <Link
        href={`/festivals/${encodeURIComponent(festivalId)}/live`}
        className="-ml-1 inline-flex min-h-11 items-center text-xs font-bold text-muted hover:text-brand"
      >
        ‹ 현장 모드
      </Link>
      <h1 className="text-2xl font-black leading-tight tracking-tight text-ink">{title}</h1>
      <p className="mt-0.5 text-[13px] font-medium leading-5 text-muted">{sub}</p>
    </div>
  );
}
