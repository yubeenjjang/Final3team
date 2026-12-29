"use client";

import { useState } from "react";
import { Clock } from "lucide-react";
import { readRouteQueryTime } from "./routeQueryTime";

export function RouteQueryTime({ routeId }: { routeId: string }) {
  const [requestedAt] = useState(() => readRouteQueryTime(routeId));
  return <section aria-label="경로 조회 시각" className="mx-4 mb-3 rounded-card border border-line-light bg-surface px-3 py-2.5 text-xs text-muted">
    <p className="flex flex-wrap items-center gap-1.5 font-semibold text-ink">
      <Clock size={14} aria-hidden="true" />경로 조회 시각:
      {requestedAt ? <time dateTime={requestedAt}>{new Date(requestedAt).toLocaleString("ko-KR", {
        timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
      })} (한국 시간)</time> : <span>확인 불가</span>}
    </p>
    <p className="mt-1">{requestedAt
      ? "이 브라우저에서 경로를 요청한 시각이에요. 출발 전 실제 운행 정보도 다시 확인해 주세요."
      : "이 브라우저에 조회 시각 기록이 없는 결과예요. 최신 정보가 필요하면 경로를 다시 찾아 주세요."}</p>
  </section>;
}
