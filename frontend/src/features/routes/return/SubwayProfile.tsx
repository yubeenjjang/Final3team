import { useState } from "react";
import type { SubwayOnboardReference } from "./api";

type Leg = SubwayOnboardReference["legs"][number];

export function SubwayProfile({ leg, line }: {leg: Leg; line?: string | null}) {
  const [day, setDay] = useState(0);
  const profiles = leg.profiles?.length ? leg.profiles : [{day_kind: leg.day_kind, slots: leg.slots ?? []}];
  const profile = profiles[day] ?? profiles[0];
  const peak = Math.max(0, ...profile.slots.map(s => s.value_pct ?? 0));
  const ceiling = Math.max(100, Math.ceil(Math.max(...profiles.flatMap(p => p.slots.map(s => s.value_pct ?? 0))) / 25) * 25);
  const maxima = profile.slots.filter(s => s.value_pct === peak);
  const label = [line, leg.board_station, leg.direction].filter(Boolean).join(" · ");
  return <article aria-label={label} className="mt-4 space-y-2 rounded-xl border border-line-light p-3 text-ink">
    <h4 className="text-sm font-bold">{label}</h4>
    <p className="text-muted">{leg.time_basis === "bounded_boarding_window"
      ? "가능한 탑승 범위에 걸친 시간대입니다. 정확한 시각은 미확정입니다."
      : "탑승 시간 미확정 · 요일별 승차역 과거 평균입니다."}</p>
    <div role="group" aria-label="통계 요일" className="flex rounded-lg bg-surface-muted p-1">
      {profiles.map((p,i) => <button type="button" key={p.day_kind} aria-pressed={profile === p}
        onClick={() => setDay(i)}
        className={`min-h-11 flex-1 rounded-md text-sm font-bold ${profile === p ? "bg-surface text-brand shadow-sm" : "text-muted"}`}>
        {p.day_kind}</button>)}
    </div>
    <div key={profile.day_kind} className="space-y-2">
      <p aria-live="polite" className="text-sm font-semibold">
        {peak > 0 ? <>표시 구간 최고 · {maxima[0].time_slot}{maxima.length > 1 ? ` 외 ${maxima.length - 1}개 시간대` : ""} <strong className="text-brand">{peak}%</strong></> : "미관측"}
      </p>
      <figure aria-label={`${profile.day_kind} 시간대별 혼잡률`}>
        <div className="flex gap-1">
          <div className="flex h-28 flex-col justify-between text-right text-[10px] text-muted">
            <span>{ceiling}%</span><span>{ceiling/2}%</span><span>0%</span>
          </div>
          <div className="min-w-0 flex-1">
            <div aria-hidden="true" className="relative flex h-28 items-end justify-around gap-px border-y border-line-light">
              <div className="absolute inset-x-0 top-1/2 border-t border-dashed border-line-strong" />
              {profile.slots.map(s => <div key={s.time_slot}
                title={s.time_slot + " · " + (s.value_pct == null ? "미관측" : s.value_pct + "%")}
                className={`relative max-w-8 flex-1 rounded-t-sm ${s.value_pct == null ? "h-full bg-surface-muted" : s.value_pct === peak ? "bg-brand" : "bg-ink/70"}`}
                style={s.value_pct == null ? undefined : {height: (100 * s.value_pct / ceiling) + "%"}} />)}
            </div>
            <div className="mt-1 flex justify-between text-[10px] text-muted">
              {profile.slots.filter((_,i,a) => i === 0 || i === a.length-1 || (a.length === 39 && [9,19,29].includes(i)))
                .map(s => <span key={s.time_slot}>{s.time_slot.replace("시",":").replace("분","")}</span>)}
            </div>
          </div>
        </div>
        <figcaption className="mt-2 text-muted">진분홍은 최고값, 회색은 미관측입니다.</figcaption>
      </figure>
      <details>
        <summary className="min-h-11 cursor-pointer py-3 text-sm font-semibold">{profile.day_kind} 시간대별 혼잡률 상세 수치</summary>
        <ul className="grid grid-cols-2 gap-x-2 text-[13px] tabular-nums md:grid-cols-3">
          {profile.slots.map(s => <li key={s.time_slot} className="border-t border-line-light py-1">
            {s.time_slot} · {s.value_pct == null ? "미관측" : s.value_pct + "%"}
          </li>)}
        </ul>
      </details>
    </div>
  </article>;
}
