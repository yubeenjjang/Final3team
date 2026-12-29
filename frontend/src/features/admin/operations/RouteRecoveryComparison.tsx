export type RouteRecoveryWindow = {
  window_at: string;
  p95_ms: number | null;
  valid_route_rate: number | null;
  offered_requests: number;
  valid_completed_count: number;
  has_latency_samples: boolean;
};

/** A15 contract: fix/d005-backend 3f5a9c36. Optional on existing incident responses. */
export type RouteRecoveryComparisonData = {
  window_seconds: 10;
  before: RouteRecoveryWindow[];
  after: RouteRecoveryWindow[];
  after_observation_limited: boolean;
};

const clock = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function formatTime(value: string) {
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? clock.format(date) : "시각 확인 불가";
}

function WindowTable({ title, rows, seconds }: { title: string; rows: RouteRecoveryWindow[]; seconds: number }) {
  return <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
    <table className="w-full min-w-[580px] text-left text-sm tabular-nums">
      <caption className="px-3 py-2 text-left font-bold text-slate-900">{title} · {seconds}초 관측 창별</caption>
      <thead className="bg-slate-100 text-xs text-slate-700"><tr>
        <th scope="col" className="px-3 py-2">관측 시각 (한국 시간)</th>
        <th scope="col" className="px-3 py-2">귀가 경로 p95</th>
        <th scope="col" className="px-3 py-2">유효 응답률</th>
        <th scope="col" className="px-3 py-2">요청 수</th>
        <th scope="col" className="px-3 py-2">유효 완료 수</th>
      </tr></thead>
      <tbody className="divide-y divide-slate-100">
        {rows.length ? rows.map((row, index) => <tr key={`${row.window_at}-${index}`}>
          <th scope="row" className="whitespace-nowrap px-3 py-2 font-normal"><time dateTime={row.window_at}>{formatTime(row.window_at)}</time></th>
          <td className="px-3 py-2">{row.has_latency_samples && row.p95_ms != null && Number.isFinite(row.p95_ms)
            ? `${row.p95_ms.toLocaleString("ko-KR", { maximumFractionDigits: 1 })} ms` : "산출 불가"}</td>
          <td className="px-3 py-2">{row.valid_route_rate != null && Number.isFinite(row.valid_route_rate)
            ? `${(row.valid_route_rate * 100).toLocaleString("ko-KR", { maximumFractionDigits: 1 })}%` : "산출 불가"}</td>
          <td className="px-3 py-2">{row.offered_requests.toLocaleString("ko-KR")}건</td>
          <td className="px-3 py-2">{row.valid_completed_count.toLocaleString("ko-KR")}건</td>
        </tr>) : <tr><td colSpan={5} className="px-3 py-4 text-slate-600">{title} 관측 데이터가 없습니다.</td></tr>}
      </tbody>
    </table>
  </div>;
}

export function RouteRecoveryComparison({ comparison }: { comparison: RouteRecoveryComparisonData }) {
  return <section aria-label="귀가 경로 복구 전후 지표" className="space-y-3 rounded-xl border border-blue-200 bg-blue-50/40 p-3">
    <h4 className="text-sm font-bold text-slate-900">귀가 경로 복구 전후 지표</h4>
    <p className="text-xs text-slate-600">귀가 경로 요청을 처리한 결과입니다. 각 {comparison.window_seconds}초 관측 창의 p95와 유효 응답률을 표시합니다.</p>
    {comparison.after_observation_limited && <p role="note" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
      단기 관측 결과입니다. 복구 후 관측 시간이 짧아 지속적인 정상 운영 여부는 추가 확인이 필요합니다.
    </p>}
    <WindowTable title="복구 전" rows={comparison.before} seconds={comparison.window_seconds} />
    <WindowTable title="복구 후" rows={comparison.after} seconds={comparison.window_seconds} />
    <p className="text-xs text-slate-600">응답 시간 표본이 없는 구간은 p95를 산출할 수 없습니다. 유효 응답률은 해당 관측 창의 요청 수와 유효 완료 수를 기준으로 합니다.</p>
  </section>;
}
