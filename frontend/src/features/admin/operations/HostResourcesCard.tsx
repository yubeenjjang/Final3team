"use client";

import { useEffect, useState } from "react";
import { ResourceView, displayTime, useAdminResource } from "../management/ManagementControls";
import styles from "./MonitoringCharts.module.css";

type Point = { at: string; cpu_percent: number | null; memory_percent: number | null };
type HostMetrics = { from: string; to: string; step_seconds: number; source: "wsl" | "aws" | null; series: Point[] };
const metrics = [
  { key: "cpu_percent", label: "CPU", color: "var(--monitoring-emerald)" },
  { key: "memory_percent", label: "메모리", color: "var(--monitoring-blue)" },
] as const;
const format = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 1 });
const usage = (value?: number | null) => value == null ? "—" : `${format.format(value)}%`;
const levels = [100, 75, 50, 25, 0];

export function HostResourcesCard({ minutes }: { minutes: number }) {
  const [clock, setClock] = useState(() => Date.now());
  const [last, setLast] = useState<{ minutes: number; data: HostMetrics }>();
  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  const resource = useAdminResource<HostMetrics>("/admin/route-metrics", {
    scope: "host",
    from: new Date(clock - minutes * 60_000).toISOString(),
    to: new Date(clock).toISOString(),
  });
  const result = resource.result?.data;
  useEffect(() => {
    if (result) setLast({ minutes, data: result });
  }, [minutes, result]);
  const visible = resource.result ?? (last?.minutes === minutes ? { data: last.data } : undefined);

  return (
    <div className={`min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm ${styles.palette}`}>
      <h4 className="text-sm font-semibold text-slate-700">서버 리소스 사용률</h4>
      <ResourceView result={visible} reload={resource.reload}>{data => <HostChart data={data} />}</ResourceView>
    </div>
  );
}

function HostChart({ data }: { data: HostMetrics }) {
  const [index, setIndex] = useState<number | null>(null);
  const points = data.series.map(point => ({ ...point, time: Date.parse(point.at) }))
    .filter(point => Number.isFinite(point.time) && (point.cpu_percent != null || point.memory_percent != null))
    .sort((a, b) => a.time - b.time);
  const requestedStart = Date.parse(data.from);
  const requestedEnd = Date.parse(data.to);
  const first = points[0]?.time;
  const last = points.at(-1)?.time;
  const step = data.step_seconds * 1000;
  const zoomed = first != null && last != null && last - first < (requestedEnd - requestedStart) * 0.75;
  const padding = zoomed ? Math.max(step / 2, (last - first) * 0.04) : 0;
  const start = zoomed ? Math.max(requestedStart, first - padding) : requestedStart;
  const end = zoomed ? Math.min(requestedEnd, last + padding) : requestedEnd;
  const span = Math.max(1, end - start);
  const x = (time: number) => 4 + 312 * (time - start) / span;
  const y = (value: number) => 108 - 102 * value / 100;
  const active = index == null ? undefined : points[Math.min(index, points.length - 1)];
  const axisTime = new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul", hourCycle: "h23", hour: "2-digit", minute: "2-digit",
    ...(span < 180_000 ? { second: "2-digit" } : {}),
    ...(span > 43_200_000 ? { month: "numeric", day: "numeric" } : {}),
  });

  return (
    <>
      <dl className="mt-1 flex flex-wrap gap-x-5 gap-y-1">
        {metrics.map(metric => (
          <div key={metric.key} className="flex items-baseline gap-1.5" style={{ color: metric.color }}>
            <dt className="text-sm font-semibold">{metric.label}</dt>
            <dd className="text-2xl font-black tabular-nums">{usage(points.findLast(point => point[metric.key] != null)?.[metric.key])}</dd>
          </div>
        ))}
      </dl>
      <div className="my-3 grid grid-cols-[2.4rem_minmax(0,1fr)] gap-x-2">
        <div aria-hidden="true" className="flex h-28 flex-col justify-between py-0.5 text-right text-[10px] tabular-nums text-slate-600">
          {levels.map(value => <span key={value}>{value}%</span>)}
        </div>
        <div className="relative"
          tabIndex={points.length ? 0 : undefined}
          aria-label="서버 리소스 사용률 추이. 방향키로 관측 시각 선택"
          onMouseMove={event => {
            if (!points.length) return;
            const rect = event.currentTarget.getBoundingClientRect();
            const time = start + ((event.clientX - rect.left) / rect.width * 320 - 4) / 312 * span;
            let nearest = 0;
            for (let i = 1; i < points.length; i++) {
              if (Math.abs(points[i].time - time) < Math.abs(points[nearest].time - time)) nearest = i;
            }
            setIndex(nearest);
          }}
          onMouseLeave={() => setIndex(null)}
          onBlur={() => setIndex(null)}
          onKeyDown={event => {
            if (!points.length || !["ArrowLeft", "ArrowRight"].includes(event.key)) return;
            event.preventDefault();
            const direction = event.key === "ArrowLeft" ? -1 : 1;
            setIndex(current => Math.max(0, Math.min(points.length - 1, (current ?? points.length) + direction)));
          }}>
          <svg viewBox="0 0 320 114" preserveAspectRatio="none" role="img" aria-label="CPU와 메모리 사용률"
            className="block h-28 w-full">
            {levels.map(value => <line key={value} x1="4" x2="316" y1={y(value)} y2={y(value)} stroke="var(--monitoring-grid)" />)}
            {metrics.map(metric => {
              let previous: number | null = null;
              const markers: { time: number; value: number }[] = [];
              const path = points.flatMap((point, pointIndex) => {
                const value = point[metric.key];
                if (value == null) {
                  previous = null;
                  return [];
                }
                const adjacent = previous != null && point.time - previous <= step * 1.1;
                const next = points[pointIndex + 1];
                if (!adjacent && (next == null || next[metric.key] == null || next.time - point.time > step * 1.1)) {
                  markers.push({ time: point.time, value });
                }
                previous = point.time;
                return [`${adjacent ? "L" : "M"} ${x(point.time)} ${y(value)}`];
              }).join(" ");
              return <g key={metric.key} stroke={metric.color}>
                <path d={path} fill="none" strokeWidth="2" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
                {markers.map(point => <circle key={point.time} cx={x(point.time)} cy={y(point.value)} r="2" fill={metric.color} />)}
              </g>;
            })}
            {active && <line x1={x(active.time)} x2={x(active.time)} y1="6" y2="108" stroke="var(--monitoring-muted)" strokeDasharray="3 3" />}
          </svg>
          {active && <p role="status" className="pointer-events-none absolute right-0 top-0 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 shadow-sm">
            {axisTime.format(active.time)} · CPU {usage(active.cpu_percent)} · 메모리 {usage(active.memory_percent)}
          </p>}
          {!points.length && <p className="absolute inset-0 m-auto h-fit w-fit rounded bg-white px-2 py-1 text-xs text-slate-600">
            {data.source ? "이 기간에 관측값 없음" : "서버 리소스 수집이 설정되지 않았습니다."}
          </p>}
        </div>
        <div aria-hidden="true" className="col-start-2 flex justify-between gap-1 px-1 text-[10px] tabular-nums text-slate-600">
          {[0, 0.25, 0.5, 0.75, 1].map(fraction => (
            <span key={fraction} className={fraction === 0.25 || fraction === 0.75 ? "hidden lg:inline" : undefined}>
              {axisTime.format(start + span * fraction)}
            </span>
          ))}
        </div>
      </div>
      {data.source && <p className="text-xs text-slate-600">
        {data.source === "aws" ? "AWS 서버 전체" : "로컬 WSL · Docker 호스트"}
        {last != null && ` · 최근 관측 ${displayTime(new Date(last).toISOString())}`}
      </p>}
      {zoomed && <p className="mt-1 text-xs text-slate-600">관측 구간 확대 · {axisTime.format(start)} ~ {axisTime.format(end)}</p>}
    </>
  );
}
