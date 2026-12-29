"use client";

import { useEffect, useState } from "react";
import { Clock3 } from "lucide-react";

// Collection runs daily. Allow one missed daily cycle before warning.
export const FESTIVAL_STALE_AFTER_MS = 48 * 60 * 60 * 1000;
const CLOCK_SKEW_MS = 5 * 60 * 1000;
const formatter = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function formatSyncedAt(timestamp: number): string {
  const parts = formatter.formatToParts(timestamp);
  const part = (name: Intl.DateTimeFormatPartTypes) => parts.find(value => value.type === name)?.value;
  return `${part("year")}.${part("month")}.${part("day")} ${part("hour")}:${part("minute")}`;
}

export function FestivalFreshness({ lastSyncedAt }: { lastSyncedAt?: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const timestamp = lastSyncedAt?.trim() ? Date.parse(lastSyncedAt) : NaN;
  const valid = Number.isFinite(timestamp) && timestamp <= now + CLOCK_SKEW_MS;
  const stale = valid && now - timestamp >= FESTIVAL_STALE_AFTER_MS;

  return (
    <section aria-label="축제 정보 갱신" className="space-y-1.5 rounded-card border border-line-light bg-surface-soft/60 px-3 py-2.5 text-xs text-muted">
      <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        <Clock3 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span className="font-semibold text-ink">마지막 정보 갱신:</span>
        {valid ? <time dateTime={new Date(timestamp).toISOString()}>{formatSyncedAt(timestamp)} (한국 시간)</time>
          : <span>갱신 시각을 확인할 수 없어요.</span>}
      </p>
      <p>축제 기본 정보의 갱신 시각이에요.</p>
      <div role="status">
        {stale ? <p className="rounded-input bg-amber-50 px-2.5 py-2 leading-relaxed text-amber-900">
          정보 갱신이 지연되고 있어요. 마지막 갱신 후 48시간 이상 지났으니 방문 전 공식 안내를 확인해 주세요.
        </p> : !valid ? <p className="leading-relaxed">방문 전 축제의 최신 공식 안내를 확인해 주세요.</p> : null}
      </div>
    </section>
  );
}
