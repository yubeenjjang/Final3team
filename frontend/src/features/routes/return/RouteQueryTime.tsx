import { Clock } from "lucide-react";

export function RouteQueryTime({ queriedAt }: { queriedAt?: string | null }) {
  // Only display the provider's timestamp. Opening a result must not create a query time.
  const valid = typeof queriedAt === "string"
    && /^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(queriedAt)
    && Number.isFinite(Date.parse(queriedAt));
  return <section aria-label="경로 조회 시각" className="mx-4 mb-3 rounded-card border border-line-light bg-surface px-3 py-2.5 text-xs text-muted">
    <p className="flex flex-wrap items-center gap-1.5 font-semibold text-ink">
      <Clock size={14} aria-hidden="true" />경로 조회 시각:
      {valid ? <time dateTime={queriedAt}>{new Date(queriedAt).toLocaleString("ko-KR", {
        timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
      })} (한국 시간)</time> : <span>확인 불가</span>}
    </p>
    <p className="mt-1">{valid
      ? "경로 제공업체에서 경로를 조회한 시각이에요. 출발 전 실제 운행 정보도 다시 확인해 주세요."
      : "조회 시각을 확인할 수 없는 결과예요. 최신 정보가 필요하면 경로를 다시 찾아 주세요."}</p>
  </section>;
}
