import Link from "next/link";
import { useState } from "react";
export function FirstBoardingComparison({data, current, requestId, initial, order, onHandoff}: {data: import("./api").BoardingComparison; current: string; requestId?: string; initial?: string; order?: string[]; onHandoff?: () => void}) {
  const [label, setLabel] = useState(initial ?? data.automatic ?? "");
  const [error, setError] = useState(false);
  const rows = order ? order.map(id => data.rows.find(r => r.candidate_id === id)) : data.rows;
  if (new Set(order).size !== (order?.length ?? 0) || rows.some(r => !r) || rows.length !== data.rows.length) return <p>경로 목록을 다시 확인해 주세요.</p>;
  const frame = data.options.find(o => o.label === label);
  if (data.rows.length < 2 || data.rows.every(r => r.reason === "지하철 없음")) return null;
  return <section className="my-3 rounded-xl bg-slate-50 p-3 text-sm text-ink">
    <strong>첫 지하철 승차역 비교 · 과거 평균</strong>
    {data.options.length ? <>
      <p>{data.automatic && label === data.automatic ? "같은 탑승 시간대의 통계입니다." : "참고용 비교 · 선택한 시간이 실제 탑승 시각으로 확정되지는 않아요."}</p>
      <select className="my-2 min-h-11 w-full text-base rounded-lg border bg-white p-2" aria-label="비교 요일과 시간" value={label}
        onChange={event => setLabel(event.target.value)}>
        <option value="">요일과 시간 선택</option>
        {data.options.map(o => <option key={o.label}>{o.label}</option>)}
      </select>
    </> : <p>같은 시간에 비교할 승차역 통계가 두 건 미만입니다.</p>}
    {(frame || !data.options.length) && <ul aria-live="polite">
      {rows.map((r, index) => {
        if (!r) return null;
        const value = frame?.values[r.candidate_id];
        return <li key={r.candidate_id} className="border-t py-2">
          <strong>{index+1}번 경로 {current === r.candidate_id && "· 선택 중"}</strong>
          {r.minutes != null && <> · {r.minutes}분</>}
          {r.extra_min != null && <> (최단 대비 +{r.extra_min}분)</>}
          {r.transfers != null && <> · 환승 {r.transfers}회</>}
          <p>{r.reason ?? <>{r.line} {r.board} → {r.alight} · {r.direction} · {value == null
            ? "공통 시간대 통계 미확인" : <b>{value}% {frame?.lowest.includes(r.candidate_id) && "· 비교 중 최저"}</b>}</>}</p>
        </li>;
      })}
    </ul>}
    {frame && requestId && <Link href="/assistant#boarding" className="inline-flex min-h-11 items-center font-semibold underline"
      onClick={event => {
        try {
          sessionStorage.setItem("return.boarding", JSON.stringify({id:requestId, current, label, order, at:Date.now()}));
          onHandoff?.();
        } catch { event.preventDefault(); setError(true); }
      }}>이 시간대로 챗봇에서 비교하기</Link>}
    {error && <p role="alert">탭 저장소에 접근할 수 없어 전달하지 못했어요.</p>}
    <p>승차역을 통과한 열차의 평균입니다. 환승 이후와 전체 경로의 실시간 혼잡은 비교하지 않아요.</p>
  </section>;
}
