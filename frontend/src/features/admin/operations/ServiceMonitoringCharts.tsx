import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Activity, AlertTriangle, Clock3, ShieldCheck, Users } from "lucide-react";

type ProviderPoint = { name: string; latency_ms: number; valid: boolean; signal?: string | null };

export type MonitoringPoint = {
  at: string;
  rps: number | null;
  mean: number | null;
  p95: number | null;
  success: number | null;
  error: number | null;
  freshness?: string;
  intervalSeconds?: number;
  providers?: ProviderPoint[];
};

export type MonitoringEvent = { at: string; label: string; stage: "normal" | "warning" | "fault" | "recovery" | "restored" | "ended" };
const colors = {
  normal: "#059669", warning: "#b45309", fault: "#e11d48",
  recovery: "#2563eb", restored: "#059669", ended: "#64748b",
};
const stageLabels: Record<MonitoringEvent["stage"], string> = {
  normal: "정상 운영", warning: "장애 조짐", fault: "장애 발생",
  recovery: "복구 진행", restored: "정상 복구", ended: "시험 종료",
};
const cardClass = "min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm";
const ranges = [[60, "60초"], [300, "5분"], [900, "15분"]] as const;
type ChartMetric = "rps" | "p95" | "provider";
const providerColors = ["#059669", "#2563eb", "#7c3aed", "#0e7490"];
const ticks = [0, .25, .5, .75, 1];

function axisMaximum(value: number) {
  const magnitude = 10 ** Math.floor(Math.log10(value));
  return ([1, 2, 2.5, 5, 10].find(step => step >= value / magnitude) ?? 10) * magnitude;
}

const clock = (at: number) => new Date(at).toLocaleTimeString("ko-KR", {
  hour12: false, timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit", second: "2-digit",
});

export function ServiceMonitoringCharts({ title, points, events, to, threshold, windowSeconds, notice, followClock = false, controls, activeCount, activeLabel, trialStart, comparison }: {
  title: string;
  points: MonitoringPoint[];
  events: MonitoringEvent[];
  to: string;
  threshold?: number | null;
  windowSeconds: number;
  notice?: string;
  followClock?: boolean;
  controls?: ReactNode;
  activeCount?: number;
  activeLabel?: string;
  trialStart?: string | null;
  comparison?: { rps?: number | null; p95?: number | null; success?: number | null };
}) {
  const chartId = useId();
  const plotElements = useRef<Partial<Record<ChartMetric, SVGSVGElement>>>({});
  const [widths, setWidths] = useState<Partial<Record<ChartMetric, number>>>({});
  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(entries => {
      const next: Partial<Record<ChartMetric, number>> = {};
      for (const { target, contentRect } of entries) {
        const key = (target as SVGSVGElement).dataset.plot as ChartMetric;
        if (contentRect.width > 0) next[key] = Math.floor(contentRect.width);
      }
      if (Object.keys(next).length) setWidths(previous => ({ ...previous, ...next }));
    });
    for (const plot of Object.values(plotElements.current)) observer.observe(plot);
    return () => observer.disconnect();
  }, []);
  const [range, setRange] = useState<number | null>(null);
  const [clockAt, setClockAt] = useState(() => Date.now());
  useEffect(() => {
    if (!followClock) return;
    const timer = window.setInterval(() => setClockAt(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [followClock]);
  const reportedEnd = Date.parse(to);
  const end = followClock ? Math.max(clockAt, reportedEnd || 0) : Number.isFinite(reportedEnd) ? reportedEnd : clockAt;
  const trialAt = trialStart ? Date.parse(trialStart) : NaN;
  const trialSeconds = Number.isFinite(trialAt) ? (end - trialAt) / 1000 + 25 : 0;
  const secondsShown = range ?? Math.min(900, Math.max(60, trialSeconds));
  const start = end - secondsShown * 1000;
  const sorted = Array.from(new Map(points.map(point => [Date.parse(point.at), point])).entries())
    .filter(([at]) => Number.isFinite(at)).sort(([a], [b]) => a - b);
  const visible = sorted.filter(([at]) => at >= start && at <= end).map(([, point]) => point);
  const latest = visible.at(-1);
  const latestAt = latest ? Date.parse(latest.at) : null;
  const timeline = events
    .filter(event => Number.isFinite(Date.parse(event.at)))
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const visibleEvents = timeline.filter(event => Date.parse(event.at) > start && Date.parse(event.at) <= end);
  const stageAt = (at: number) => timeline.filter(event => Date.parse(event.at) <= at).at(-1)?.stage ?? "normal";
  const bands = [
    { at: start, stage: stageAt(start) },
    ...visibleEvents.map(event => ({ at: Date.parse(event.at), stage: event.stage })),
  ];
  const live = followClock && latestAt != null && end - latestAt <= Math.max(5, windowSeconds * 4) * 1000;
  const metric = (key: "rps" | "p95" | "success") => [...visible].reverse().find(point => point[key] != null)?.[key];
  const cards = [
    { label: "사용자 요청량", value: metric("rps"), unit: " RPS", icon: Users, baseline: comparison?.rps, baselineLabel: "정상 구간" },
    { label: "p95 응답 시간", value: metric("p95"), unit: " ms", icon: Clock3, baseline: comparison?.p95, baselineLabel: "복구 전" },
    { label: "유효 응답률", value: metric("success"), unit: "%", icon: ShieldCheck, baseline: comparison?.success, baselineLabel: "복구 전" },
    { label: "진행 중 장애", value: activeCount, unit: "건", icon: AlertTriangle, description: activeLabel },
  ];

  function chart(label: string, key: ChartMetric, unit: string) {
    const external = key === "provider";
    const providerNames = [...new Set(visible.flatMap(point => (point.providers ?? []).map(item => item.name)))];
    const width = widths[key] ?? 360;
    const height = 180;
    const left = 45;
    const right = Math.max(left + 1, width - 12);
    const top = 30;
    const bottom = height - 28;
    const plotWidth = right - left;
    const idle = key === "rps" && visible.length > 0 && visible.every(point => point.rps === 0);
    const valueOf = (point: MonitoringPoint) => key === "p95" ? point.p95 : point.rps;
    const hasSamples = external ? providerNames.length > 0 : visible.some(point => valueOf(point) != null);
    const limit = key === "p95" ? threshold : null;
    const peak = Math.max(limit ?? 0, ...visible.map(point => external
      ? Math.max(0, ...(point.providers ?? []).map(provider => provider.latency_ms))
      : valueOf(point) ?? 0));
    const max = axisMaximum(Math.max(1, peak * 1.12));
    const x = (at: number) => left + (at - start) / (end - start) * plotWidth;
    const clipId = chartId + key;
    const strokeId = clipId + "-stroke";
    const fadeId = clipId + "-fade";
    const maskId = clipId + "-mask";
    const y = (value: number) => bottom - 4 - value / max * (bottom - top - 4);
    function trace() {
      const runs: { at: number; value: number; interval: number }[][] = [];
      for (const [at, point] of sorted) {
        const interval = (point.intervalSeconds ?? windowSeconds) * 1000;
        if (at < start - interval || at > end) continue;
        const value = valueOf(point);
        if (value == null || !Number.isFinite(value)) continue;
        const lastRun = runs.at(-1);
        const previous = lastRun?.at(-1);
        // Adjacent aggregation windows can touch. An unobserved full window stays a gap.
        if (lastRun && previous && at - previous.at <= Math.max(interval, previous.interval) + 100) {
          lastRun.push({ at, value, interval });
        } else {
          runs.push([{ at, value, interval }]);
        }
      }
      const paths = runs.map(run => {
        const first = run[0];
        const last = run[run.length - 1];
        // A lone aggregate covers its reported time bucket, so draw its measured interval.
        const begin = run.length === 1 ? first.at - first.interval : first.at;
        const line = `M ${x(begin)} ${y(first.value)}` +
          (run.length === 1 ? ` L ${x(last.at)} ${y(last.value)}` :
            run.slice(1).map(point => ` L ${x(point.at)} ${y(point.value)}`).join(""));
        return { line, area: `${line} V ${y(0)} H ${x(begin)} Z` };
      });
      const last = runs.at(-1)?.at(-1);
      const color = idle ? "#94a3b8" : `url(#${strokeId})`;
      const latestColor = colors[stageAt(last?.at ?? 0)];
      return <>
        {paths.length > 0 && <path d={paths.map(path => path.area).join(" ")}
          fill={color} mask={`url(#${maskId})`} />}
        {paths.length > 0 && <path d={paths.map(path => path.line).join(" ")} fill="none"
          stroke={color} strokeWidth={idle ? 1.5 : 2.4}
          strokeLinejoin="round" strokeLinecap="round" strokeDasharray={idle ? "4 3" : undefined} />}
        {!idle && last && last.at >= start && <g>
          {live && <circle cx={x(last.at)} cy={y(last.value)} r="7" fill={latestColor}
            className="motion-safe:animate-pulse" opacity=".20" />}
          <circle cx={x(last.at)} cy={y(last.value)} r="3.5" fill="white" stroke={latestColor} strokeWidth="2" />
        </g>}
      </>;
    }
    function supplierTraces() {
      return providerNames.map((name, index) => {
        const color = providerColors[index % providerColors.length];
        let previous: { at: number; value: number } | undefined;
        const lines: string[] = [];
        const failures: { at: number; value: number; signal?: string | null }[] = [];
        for (const point of visible) {
          const provider = point.providers?.find(item => item.name === name);
          if (!provider) continue;
          const at = Date.parse(point.at);
          const value = provider.latency_ms;
          if (!provider.valid) {
            failures.push({ at, value, signal: provider.signal });
            previous = undefined;
            continue;
          }
          const interval = (point.intervalSeconds ?? windowSeconds) * 1000;
          if (previous && at - previous.at <= interval + 100) {
            lines.push(`M ${x(previous.at)} ${y(previous.value)} L ${x(at)} ${y(value)}`);
          } else {
            lines.push(`M ${x(at - interval)} ${y(value)} H ${x(at)}`);
          }
          previous = { at, value };
        }
        return <g key={name}>
          {lines.length > 0 && <path d={lines.join(" ")} fill="none" stroke={color} strokeWidth="2" />}
          {failures.map(failure => <text key={failure.at} x={x(failure.at)} y={y(failure.value) + 4}
            fontSize="15" textAnchor="middle" fill={colors.fault}>×<title>{name} · {failure.signal === "timeout"
              ? "시간 초과" : failure.signal === "connect" ? "연결 실패" : "응답 불가"}</title></text>)}
        </g>;
      });
    }
    const initialColor = colors[stageAt(start)];
    let colorBefore = initialColor;
    const colorStops = visibleEvents.flatMap(event => {
      const offset = (Date.parse(event.at) - start) / (end - start);
      const next = colors[event.stage];
      const stops = [{ offset, color: colorBefore }, { offset, color: next }];
      colorBefore = next;
      return stops;
    });
    const Icon = key === "p95" ? Clock3 : Activity;
    return <div className={cardClass}>
      <header className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-base font-extrabold text-slate-900">
          <Icon size={18} className="text-slate-500" aria-hidden="true" />
          {label} <span className="text-xs font-normal text-slate-500">({unit})</span>
        </h3>
        {idle && <span className="text-xs text-slate-500">유입 요청 없음</span>}
      </header>
      <div className="relative">
      <svg ref={node => { if (node) plotElements.current[key] = node; }} data-plot={key}
        height={height} role="img" aria-label={label} className="block w-full">
        <defs>
          <clipPath id={clipId}><rect x={left} y={top - 8} width={plotWidth} height={bottom - top + 11} /></clipPath>
          <linearGradient id={strokeId} gradientUnits="userSpaceOnUse" x1={x(start)} x2={x(end)} y1="0" y2="0">
            <stop offset="0" stopColor={initialColor} />
            {colorStops.map(({ offset, color }, index) => <stop key={index} offset={offset} stopColor={color} />)}
            <stop offset="1" stopColor={colorBefore} />
          </linearGradient>
          <linearGradient id={fadeId} x1="0" x2="0" y1="0" y2="1" gradientUnits="objectBoundingBox">
            <stop offset="0" stopColor="white" stopOpacity=".22" />
            <stop offset="1" stopColor="white" stopOpacity=".02" />
          </linearGradient>
          <mask id={maskId} maskUnits="userSpaceOnUse" x={x(start) - plotWidth} y={top - 8}
            width={plotWidth * 3} height={bottom - top + 16}>
            <rect x={x(start) - plotWidth} y={top} width={plotWidth * 3} height={bottom - top} fill={`url(#${fadeId})`} />
          </mask>
        </defs>
        {ticks.map(level => <g key={level}>
          <line x1={left} x2={right} y1={y(max * level)} y2={y(max * level)} stroke="#e2e8f0" />
          <text x={left - 7} y={y(max * level) + 4} textAnchor="end" fontSize="11" fill="#64748b">
            {Number((max * level).toFixed(2)).toLocaleString("ko-KR")}
          </text>
        </g>)}
        <g clipPath={`url(#${clipId})`}>
          {bands.map((band, index) => {
            const width = x(bands[index + 1]?.at ?? end) - x(band.at);
            if (width <= 0) return null;
            const color = colors[band.stage];
            return <g key={index}>
              <rect x={x(band.at)} y={top - 8} width={width} height={bottom - top + 8}
                fill={color} fillOpacity=".065" />
              {width >= 76 && <g>
                <rect x={x(band.at) + width / 2 - 36} y={top - 8} width="72" height="16" rx="8" fill="white" />
                <text x={x(band.at) + width / 2} y={top + 3.5} textAnchor="middle" fontSize="10"
                  fontWeight="700" fill={color}>{stageLabels[band.stage]}</text>
              </g>}
            </g>;
          })}
          {visibleEvents.map(event =>
            <line key={event.at + event.label} x1={x(Date.parse(event.at))} x2={x(Date.parse(event.at))}
              y1={top + 8} y2={bottom} stroke={colors[event.stage]} strokeDasharray="3 4">
              <title>{event.label} {clock(Date.parse(event.at))}</title>
            </line>)}
          {limit != null && <line x1={left} x2={right} y1={y(limit)} y2={y(limit)}
            stroke={colors.fault} strokeDasharray="5 4" />}
          {external ? supplierTraces() : trace()}
        </g>
        {limit != null && <text x={right - 4} y={y(limit) - 5} textAnchor="end" fontWeight="700"
          fontSize="11" fill={colors.fault}>감지 기준 {limit.toLocaleString("ko-KR")} ms</text>}
        {ticks.map(level => <text key={level} x={left + plotWidth * level} y={height - 9}
          textAnchor={level === 0 ? "start" : level === 1 ? "end" : "middle"} fontSize="11" fill="#64748b">
          {clock(start + (end - start) * level)}
        </text>)}
      </svg>
      {external && providerNames.length > 0 && <ul aria-label="외부 API 범례" className="flex flex-wrap gap-3 text-xs">
        {providerNames.map((name, index) => <li key={name} style={{ color: providerColors[index % providerColors.length] }}>● {name}</li>)}
      </ul>}
      {!hasSamples && <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
        <p className="rounded-md bg-white/95 px-3 py-2 text-sm text-slate-600">
          {visible.length && visible.every(point => point.rps === 0) ? "이 구간에 처리된 요청이 없습니다." : "표시할 관측값이 없습니다."}
        </p>
      </div>}
      </div>
    </div>;
  }

  return <section aria-label={title} className="space-y-2.5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="text-sm font-extrabold text-slate-800">{title}</h2>
        {latestAt != null && <span className="text-xs text-slate-600">
          {live && <span className="mr-2 font-bold text-emerald-700">● 실시간</span>}
          최근 관측 {clock(latestAt)}
        </span>}
      </div>
      <div aria-label="조회 범위" className="flex flex-wrap items-center gap-1.5">
        {controls}
        {trialStart && <button type="button" aria-pressed={range === null} onClick={() => setRange(null)}
          className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs font-semibold aria-pressed:bg-slate-800 aria-pressed:text-white">시험 전체</button>}
        {ranges.map(([seconds, name]) => <button key={seconds} type="button"
          aria-pressed={(range ?? (trialStart ? null : 60)) === seconds} onClick={() => setRange(seconds)}
          className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs font-semibold aria-pressed:bg-slate-800 aria-pressed:text-white">{name}</button>)}
      </div>
    </div>
    <dl className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
      {cards.map(({ label, value, unit, icon: Icon, baseline, baselineLabel, description }, index) => {
        const change = value != null && baseline != null
          ? index === 2 ? value - baseline : baseline > 0 ? 100 * (value - baseline) / baseline : null
          : null;
        const isPositive = index === 1 ? change != null && change < 0 : index === 2 && change != null && change > 0;
        return <div key={label} className={cardClass}>
          <dt className="flex items-center gap-2 text-sm font-bold">
            <Icon size={17} className={index === 2 ? "text-emerald-600" : index === 3 ? "text-rose-600" : "text-slate-500"} aria-hidden="true" />{label}
          </dt>
          <dd className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className={"text-2xl font-black tabular-nums " + (index === 3 && value ? "text-rose-600" : "text-slate-950")}>
              {value == null ? "—" : value.toLocaleString("ko-KR", { maximumFractionDigits: index === 1 ? 0 : 1 }) + unit}
            </span>
            {change != null && Math.abs(change) >= .05 && <span className={"rounded-full px-2 py-0.5 text-xs font-bold " +
              (isPositive ? "bg-emerald-100 text-emerald-800" : "bg-rose-50 text-rose-800")}>
              {change > 0 ? "+" : "−"}{Math.abs(change).toFixed(1)}{index === 2 ? "%p" : "%"}
            </span>}
          </dd>
          {(baseline != null || description) && <dd className="mt-1 text-xs text-slate-600">
            {baseline != null ? baselineLabel + " " + baseline.toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + unit : description}
          </dd>}
        </div>;
      })}
    </dl>
    <div className="grid min-w-0 gap-2.5 lg:grid-cols-2">
      {chart("사용자 요청량", "rps", "RPS")}
      {chart("p95 응답 시간", "p95", "ms")}
    </div>
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
      <ul aria-label="그래프 구간 범례" className="flex flex-wrap gap-x-3 gap-y-1">
        {(Object.keys(stageLabels) as (keyof typeof stageLabels)[]).filter(stage => stage !== "ended" || bands.some(band => band.stage === stage))
          .map(stage => <li key={stage} style={{ color: colors[stage] }}>● {stageLabels[stage]}</li>)}
      </ul>
      <p role="status">{notice}{latest?.freshness && " · " + latest.freshness}</p>
    </div>
    <details className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm">
      <summary className="cursor-pointer font-semibold text-slate-700">외부 API 응답 상세</summary>
      <div className="mt-2">{chart("외부 API 응답 상태", "provider", "ms")}</div>
    </details>
  </section>;
}
