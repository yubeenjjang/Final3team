import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Activity, AlertTriangle, Clock3, Database, Plug, ShieldCheck, Users } from "lucide-react";
import styles from "./MonitoringCharts.module.css";

type ProviderPoint = { name: string; latency_ms: number; valid: boolean; signal?: string | null };

export type MonitoringPoint = {
  at: string;
  rps: number | null;
  mean: number | null;
  p95: number | null;
  dbP95?: number | null;
  success: number | null;
  error: number | null;
  freshness?: string;
  intervalSeconds?: number;
  providers?: ProviderPoint[];
};

export type TrafficBucket = { at: string; count: number };
export type TrafficCount = TrafficBucket & { fiveSecondCount: number | null };

export type MonitoringEvent = { at: string; label: string; stage: "normal" | "warning" | "injected" | "threshold" | "fault" | "validation_wait" | "recovery" | "restored" | "warning_cleared" | "ended" };
const colors = {
  normal: "var(--monitoring-emerald)", warning: "var(--monitoring-amber)", injected: "var(--monitoring-orange)", threshold: "var(--monitoring-orange)", fault: "var(--monitoring-rose)",
  validation_wait: "var(--monitoring-muted)", recovery: "var(--monitoring-blue)", restored: "var(--monitoring-emerald)", warning_cleared: "var(--monitoring-emerald)", ended: "var(--monitoring-muted)",
};
const stageLabels: Record<MonitoringEvent["stage"], string> = {
  normal: "정상 운영", warning: "장애 조짐", injected: "장애 주입", fault: "장애 감지",
  threshold: "임계값 초과", validation_wait: "재검증 대기", recovery: "복구 진행", restored: "장애 후 정상화", warning_cleared: "조짐 후 정상화", ended: "시험 종료",
};
const cardClass = "min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm";
const ranges = [[60, "60초"], [300, "5분"], [900, "15분"]] as const;
type ChartMetric = "rps" | "p95" | "provider" | "db";
const providerColors = ["var(--monitoring-emerald)", "var(--monitoring-blue)", "var(--monitoring-violet)", "var(--monitoring-cyan)"];
const providerFailures: Record<string, string> = {
  connect: "연결 실패", timeout: "응답 시간 초과", server_error: "서버 오류",
  rate_limited: "호출 제한", stale: "오래된 응답", circuit_open: "호출 차단",
};
const ticks = [0, .25, .5, .75, 1];
const clockRefreshMs = 500;
const plotLeft = 45;
const plotRightInset = 12;

function axisMaximum(value: number) {
  const magnitude = 10 ** Math.floor(Math.log10(value));
  return ([1, 2, 2.5, 5, 10].find(step => step >= value / magnitude) ?? 10) * magnitude;
}

const clock = (at: number) => new Date(at).toLocaleTimeString("ko-KR", {
  hour12: false, timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit", second: "2-digit",
});

export function ServiceMonitoringCharts({ title, points, events, to, threshold, dbThreshold, windowSeconds, notice, followClock = false, controls, activeCount, activeLabel, trialStart, comparison, showTrafficStages = true, latencyFaultMetric, trafficCounts, trafficBuckets, pendingTraffic, fitTrialRange = false, userLatencyEvents, showCrowdProviderErrors = false, collectingFirstSample = false, databasePoints, previewPoints = [], initialRange = null }: {
  title: string;
  points: MonitoringPoint[];
  previewPoints?: MonitoringPoint[];
  events: MonitoringEvent[];
  userLatencyEvents?: MonitoringEvent[];
  showCrowdProviderErrors?: boolean;
  collectingFirstSample?: boolean;
  databasePoints?: MonitoringPoint[];
  to: string;
  threshold?: number | null;
  dbThreshold?: number | null;
  windowSeconds: number;
  notice?: string;
  followClock?: boolean;
  initialRange?: (typeof ranges)[number][0] | null;
  controls?: ReactNode;
  activeCount?: number;
  activeLabel?: string;
  trialStart?: string | null;
  showTrafficStages?: boolean;
  latencyFaultMetric?: "p95" | "db";
  trafficCounts?: TrafficCount[];
  trafficBuckets?: TrafficBucket[];
  pendingTraffic?: TrafficBucket | null;
  fitTrialRange?: boolean;
  comparison?: { rps?: number | null; p95?: number | null; success?: number | null };
}) {
  const chartId = useId();
  const plotElements = useRef<Partial<Record<ChartMetric, SVGSVGElement>>>({});
  const [widths, setWidths] = useState<Partial<Record<ChartMetric, number>>>({});
  const previousWindow = useRef<{ start: number; end: number; range: number | null; widths: typeof widths } | null>(null);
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
  const [range, setRange] = useState<number | null>(initialRange);
  const [trafficWindow, setTrafficWindow] = useState<1 | 5>(5);
  const [clockAt, setClockAt] = useState(() => Date.now());
  useEffect(() => {
    if (!followClock) return;
    setClockAt(Date.now());
    const timer = window.setInterval(() => setClockAt(Date.now()), clockRefreshMs);
    return () => window.clearInterval(timer);
  }, [followClock]);
  const reportedEnd = Date.parse(to);
  const end = followClock ? clockAt : Number.isFinite(reportedEnd) ? reportedEnd : clockAt;
  const trialAt = trialStart ? Date.parse(trialStart) : NaN;
  const trialSeconds = Number.isFinite(trialAt) ? (end - trialAt) / 1000 : 0;
  const secondsShown = range ?? Math.min(900, fitTrialRange
    ? Math.max(windowSeconds * 2, trialSeconds)
    : Math.max(60, trialSeconds + 25));
  const start = end - secondsShown * 1000;
  useLayoutEffect(() => {
    const previous = previousWindow.current;
    previousWindow.current = { start, end, range, widths };
    if (!followClock || !previous || previous.range !== range ||
        window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const elapsed = end - previous.end;
    if (elapsed <= 0 || elapsed > clockRefreshMs * 2) return;

    // Map the new plot to the previous time window, then glide to its current position.
    // Moving the SVG layer leaves the measured values, grid and axes unchanged.
    const oldSpan = previous.end - previous.start;
    const scale = (end - start) / oldSpan;
    const animations: Animation[] = [];
    for (const [metric, svg] of Object.entries(plotElements.current)) {
      const key = metric as ChartMetric;
      if (previous.widths[key] !== widths[key]) continue;
      const layer = svg.querySelector<SVGGElement>("[data-timeline-layer]");
      if (!layer || typeof layer.animate !== "function" || svg.clientWidth === 0) continue;
      const spanPx = Math.max(1, (widths[key] ?? 360) - plotLeft - plotRightInset);
      const offset = (start - previous.start) * spanPx / oldSpan + plotLeft * (1 - scale);
      if (Math.abs(offset) < .01 && Math.abs(scale - 1) < .0001) continue;
      animations.push(layer.animate([
        { transform: "translateX(" + offset + "px) scaleX(" + scale + ")" },
        { transform: "none" },
      ], { duration: Math.min(elapsed, clockRefreshMs), easing: "linear" }));
    }
    return () => animations.forEach(animation => animation.cancel());
  }, [start, end, range, followClock, widths]);
  const sorted = Array.from(new Map(points.map(point => [Date.parse(point.at), point])).entries())
    .filter(([at]) => Number.isFinite(at)).sort(([a], [b]) => a - b);
  const visible = sorted.filter(([at]) => at >= start && at <= end).map(([, point]) => point);
  const latest = visible.at(-1);
  const latestAt = latest ? Date.parse(latest.at) : null;
  function timelineFor(source: MonitoringEvent[]) {
    const timeline = source
      .filter(event => Number.isFinite(Date.parse(event.at)))
      .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
    const visibleEvents = timeline.filter(event => Date.parse(event.at) > start && Date.parse(event.at) <= end);
    const stageAt = (at: number) => timeline.filter(event => Date.parse(event.at) <= at).at(-1)?.stage ?? "normal";
    const bands = [
      { at: start, stage: stageAt(start) },
      ...visibleEvents.map(event => ({ at: Date.parse(event.at), stage: event.stage })),
    ];
    return { stageAt, visibleEvents, bands };
  }
  const globalTimeline = timelineFor(events);
  const userTimeline = userLatencyEvents ? timelineFor(userLatencyEvents) : globalTimeline;
  const live = followClock && latestAt != null && end - latestAt <= Math.max(5, windowSeconds * 4) * 1000;
  const recent = [...visible].reverse();
  const metric = (key: "rps" | "p95" | "success") => recent.find(point => point[key] != null)?.[key];
  const preview = previewPoints.map(point => ({ ...point, intervalSeconds: 1 }));
  const providerSeries = [...sorted.map(([, point]) => point), ...preview]
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const visibleProviders = providerSeries.filter(point => Date.parse(point.at) >= start && Date.parse(point.at) <= end);
  const latestProviders = [...visibleProviders].reverse().find(point => point.providers?.length)?.providers ?? [];
  const serviceStage = (latencyFaultMetric === "db" ? globalTimeline : userTimeline).stageAt(end);
  const currentP95 = metric("p95");
  const detectionP95 = latencyFaultMetric === "db" ? recent.find(point => point.dbP95 != null)?.dbP95 : currentP95;
  const detectionLimit = latencyFaultMetric === "db" ? dbThreshold : threshold;
  const overThreshold = detectionLimit != null && detectionP95 != null && detectionP95 > detectionLimit;
  const detectionText = serviceStage === "validation_wait" ? stageLabels.validation_wait
    : serviceStage === "recovery" ? "복구 진행 중"
    : serviceStage === "fault" ? "서버 장애 감지"
    : serviceStage === "restored" || serviceStage === "warning_cleared" ? stageLabels[serviceStage]
    : serviceStage === "ended" ? "시험 종료"
    : overThreshold || serviceStage === "threshold" ? "임계값 초과 · 장애 확인 중"
    : serviceStage === "injected" ? "장애 주입 · 관측 중"
    : serviceStage === "normal" && detectionP95 != null ? "정상 운영"
    : detectionP95 != null ? "임계값 이하" : "관측 대기";
  const pendingStart = pendingTraffic ? Date.parse(pendingTraffic.at) : null;
  const pendingEnd = pendingStart == null ? null : Math.min(end, pendingStart + windowSeconds * 1000);
  const trafficReadings = trafficBuckets
    ? [
      ...trafficBuckets.map(point => ({ at: Date.parse(point.at), value: point.count, interval: windowSeconds * 1000 })),
      ...(pendingTraffic && pendingStart != null && pendingEnd != null && pendingEnd > pendingStart
        ? [{ at: pendingEnd, value: pendingTraffic.count, interval: pendingEnd - pendingStart }] : []),
    ]
    : trafficCounts?.map(point => ({
      at: Date.parse(point.at),
      value: trafficWindow === 1 ? point.count : point.fiveSecondCount,
      interval: 1000,
    }));
  const trafficLabel = pendingTraffic ? "현재 구간 요청"
    : trafficBuckets ? `완료된 ${windowSeconds}초 구간 요청`
    : trafficWindow === 1 ? "최근 1초 요청" : "최근 5초 요청";
  const latestCount = trafficReadings?.filter(point =>
    point.at >= start && point.at <= end && point.value != null,
  ).at(-1)?.value;
  const cards = [
    trafficReadings
      ? { label: trafficLabel, value: latestCount, unit: "건", icon: Users }
      : { label: "사용자 요청량", value: metric("rps"), unit: " RPS", icon: Users, baseline: comparison?.rps, baselineLabel: "정상 구간" },
    { label: "p95 응답 시간", value: metric("p95"), unit: " ms", icon: Clock3, baseline: comparison?.p95, baselineLabel: "복구 전" },
    { label: "유효 응답률", value: metric("success"), unit: "%", icon: ShieldCheck, baseline: comparison?.success, baselineLabel: "복구 전" },
    { label: "진행 중 장애", value: activeCount, unit: "건", icon: AlertTriangle, description: activeLabel },
  ];

  function chart(label: string, key: ChartMetric, unit: string) {
    const external = key === "provider";
    const showObservationGaps = !comparison && (key === "p95" || external);
    const currentTraffic = key === "rps" ? trafficReadings : undefined;
    const countTraffic = currentTraffic != null;
    const fixedTraffic = key === "rps" && trafficBuckets != null;
    const { stageAt, visibleEvents, bands } = key === "p95" ? userTimeline : globalTimeline;
    const showStages = latencyFaultMetric
      ? key === latencyFaultMetric
      : key === "p95" || (key === "rps" && showTrafficStages);
    const providerNames = [...new Set(providerSeries.flatMap(point => (point.providers ?? []).map(item => item.name)))];
    const width = widths[key] ?? 360;
    const height = 180;
    const left = plotLeft;
    const right = Math.max(left + 1, width - plotRightInset);
    const top = 30;
    const bottom = height - 28;
    const plotWidth = right - left;
    const limit = latencyFaultMetric && !showStages
      ? null
      : key === "p95" ? threshold : key === "db" ? dbThreshold : null;
    const metricPoints = key === "db" && databasePoints
      ? databasePoints.map(point => [Date.parse(point.at), { ...point, intervalSeconds: 1 }] as const)
      : key === "p95" || key === "db"
        ? new Map([...sorted, ...preview.map(point => [Date.parse(point.at), point] as const)])
        : sorted;
    const readings = currentTraffic ?? [...metricPoints].sort(([a], [b]) => a - b).map(([at, point]) => ({
      at, value: key === "p95" ? point.p95 : key === "db" ? point.dbP95 : point.rps,
      interval: (point.intervalSeconds ?? windowSeconds) * 1000,
    }));
    const plotted = readings.filter(point => point.at >= start && point.at <= end && point.value != null);
    const idle = key === "rps" && plotted.length > 0 && plotted.every(point => point.value === 0);
    const hasSamples = external ? latestProviders.length > 0 : plotted.length > 0;
    const peak = external
      ? Math.max(0, ...visibleProviders.flatMap(point => (point.providers ?? []).filter(provider => provider.valid).map(provider => provider.latency_ms)))
      : Math.max(limit ?? 0, ...plotted.map(point => point.value ?? 0));
    const max = countTraffic ? Math.max(4, Math.ceil(peak * 1.12 / 4) * 4) : axisMaximum(Math.max(1, peak * 1.12));
    const x = (at: number) => left + (at - start) / (end - start) * plotWidth;
    const clipId = chartId + key;
    const strokeId = clipId + "-stroke";
    const fadeId = clipId + "-fade";
    const maskId = clipId + "-mask";
    const y = (value: number) => bottom - 4 - value / max * (bottom - top - 4);
    function trace() {
      const runs: { at: number; value: number; interval: number }[][] = [];
      for (const { at, value, interval } of readings) {
        if (at < start - interval || at > end) continue;
        if (value == null || !Number.isFinite(value)) continue;
        const lastRun = runs.at(-1);
        const previous = lastRun?.at(-1);
        // Adjacent aggregation windows can touch. An unobserved full window stays a gap.
        if (lastRun && previous && at - interval - previous.at <= 100) {
          lastRun.push({ at, value, interval });
        } else {
          runs.push([{ at, value, interval }]);
        }
      }
      const paths = runs.map(run => {
        const first = run[0];
        const last = run[run.length - 1];
        // Each value covers its measured bucket. Join bucket centers only where observations touch.
        const begin = first.at - first.interval;
        const origin = "M " + x(begin) + " " + y(first.value);
        const line = fixedTraffic
          ? origin + run.map(point => ` H ${x(point.at - point.interval)} V ${y(point.value)} H ${x(point.at)}`).join("")
          : origin + run.map(point => " L " + x(point.at - point.interval / 2) + " " + y(point.value)).join("") +
            " L " + x(last.at) + " " + y(last.value);
        return { line, area: line + " V " + y(0) + " H " + x(begin) + " Z" };
      });
      const gaps = showObservationGaps ? runs.slice(1).map((run, index) => {
        const previous = runs[index].at(-1)!;
        const first = run[0];
        return `M ${x(previous.at)} ${y(previous.value)} L ${x(first.at - first.interval)} ${y(first.value)}`;
      }) : [];
      const last = runs.at(-1)?.at(-1);
      const color = idle ? "var(--monitoring-idle)" : `url(#${strokeId})`;
      const latestColor = showStages ? colors[stageAt(last?.at ?? 0)] : colors.normal;
      return <>
        {paths.length > 0 && <path d={paths.map(path => path.area).join(" ")}
          fill={color} mask={`url(#${maskId})`} />}
        {paths.length > 0 && <path d={paths.map(path => path.line).join(" ")} fill="none"
          stroke={color} strokeWidth={idle ? 1.5 : 2.4}
          strokeLinejoin="round" strokeLinecap="round" strokeDasharray={idle ? "4 3" : undefined} />}
        {gaps.length > 0 && <path d={gaps.join(" ")} fill="none" stroke="var(--monitoring-muted)" strokeWidth="1.6"
          strokeDasharray="4 3"><title>관측 없음</title></path>}
        {fixedTraffic && followClock && last && last.at >= start && last.at < end &&
          <path d={`M ${x(last.at)} ${y(last.value)} H ${x(end)}`} stroke={latestColor} strokeWidth={2}
            strokeDasharray="4 3"><title>마지막 완료 구간 값 · 다음 관측값 대기</title></path>}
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
        const gaps: string[] = [];
        const failures: { at: number; from: number; signal?: string | null }[] = [];
        for (const point of visibleProviders) {
          const provider = point.providers?.find(item => item.name === name);
          if (!provider) continue;
          const at = Date.parse(point.at);
          const from = Math.max(start, at - (point.intervalSeconds ?? windowSeconds) * 1000);
          if (!provider.valid) {
            failures.push({ at, from, signal: provider.signal });
            previous = undefined;
            continue;
          }
          const value = provider.latency_ms;
          if (previous && from - previous.at <= 100) {
            lines.push("M " + x(previous.at) + " " + y(previous.value) + " L " + x(at) + " " + y(value));
          } else {
            lines.push("M " + x(from) + " " + y(value) + " H " + x(at));
            if (showObservationGaps && previous) {
              gaps.push(`M ${x(previous.at)} ${y(previous.value)} L ${x(from)} ${y(value)}`);
            }
          }
          previous = { at, value };
        }
        const markerY = top + (index % 3) * 6;
        return <g key={name}>
          {lines.length > 0 && <path d={lines.join(" ")} fill="none" stroke={color} strokeWidth="2.4" strokeLinecap="round" />}
          {gaps.length > 0 && <path d={gaps.join(" ")} fill="none" stroke={color} strokeWidth="1.6"
            strokeOpacity=".7" strokeDasharray="4 3"><title>{name} · 관측 없음</title></path>}
          {failures.map(({ at, from, signal }) => <g key={at} role="img"
            aria-label={`${name} · ${providerFailures[signal ?? ""] ?? "유효 응답 없음"}`}>
            <rect x={x(from)} y={top - 8} width={x(at) - x(from)} height={bottom - top + 8}
              fill={colors.fault} fillOpacity=".05" />
            <text x={(x(from) + x(at)) / 2} y={markerY + 3} fontSize="15" fontWeight="800"
              textAnchor="middle" fill={colors.fault}>×</text>
            <title>{name} · {providerFailures[signal ?? ""] ?? "유효 응답 없음"} · {clock(at)}</title>
          </g>)}
        </g>;
      });
    }
    const initialColor = showStages ? colors[stageAt(start)] : colors.normal;
    let colorBefore = initialColor;
    const colorStops = (showStages ? visibleEvents : []).flatMap(event => {
      const offset = (Date.parse(event.at) - start) / (end - start);
      const next = colors[event.stage];
      const stops = [{ offset, color: colorBefore }, { offset, color: next }];
      colorBefore = next;
      return stops;
    });
    const Icon = external ? Plug : key === "p95" ? Clock3 : key === "db" ? Database : Activity;
    return <div className={cardClass}>
      <header className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-base font-extrabold text-slate-900">
          <Icon size={18} className="text-slate-500" aria-hidden="true" />
          {label} <span className="text-xs font-normal text-slate-500">({unit})</span>
        </h3>
        {fixedTraffic ? <span className="text-xs font-semibold text-slate-600">고정 {windowSeconds}초</span>
          : countTraffic ? <div role="group" aria-label="요청량 집계 간격"
          className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50 p-0.5">
          {([1, 5] as const).map(seconds => <button key={seconds} type="button" onClick={() => setTrafficWindow(seconds)}
            aria-pressed={trafficWindow === seconds}
            className="whitespace-nowrap rounded-md px-2 py-1 text-xs font-bold text-slate-600 aria-pressed:bg-slate-800 aria-pressed:text-white">
            {seconds === 1 ? "1초 단위" : "최근 5초"}
          </button>)}
        </div> : idle && <span className="text-xs text-slate-500">유입 요청 없음</span>}
      </header>
      <p className="mt-1 text-xs text-slate-600">
        {external ? showCrowdProviderErrors ? "혼잡 정보 API별 응답 시간 · × 오류 발생" : "공급원 응답 시간 · × 연결 실패 또는 응답 오류"
          : fixedTraffic ? `고정 ${windowSeconds}초 구간별 유입 요청 건수${pendingTraffic ? " · 현재 관측값 포함" : ""}`
          : countTraffic ? (trafficWindow === 1 ? "1초마다 들어온 요청 건수" : "최근 5초 동안 들어온 요청 건수")
          : key === "rps" ? "초당 유입 요청 수" : key === "db" ? (databasePoints ? "로컬 DB 확인 쿼리 응답 시간" : "구간별 DB 조회 시간 P95") : "구간별 사용자 요청 처리 시간 P95"}
        {showObservationGaps && " · 점선은 관측 없음"}
      </p>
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
          <line x1={left} x2={right} y1={y(max * level)} y2={y(max * level)} stroke="var(--monitoring-grid)" />
          <text x={left - 7} y={y(max * level) + 4} textAnchor="end" fontSize="11" fill="var(--monitoring-muted)">
            {Number((max * level).toFixed(2)).toLocaleString("ko-KR")}
          </text>
        </g>)}
        <g clipPath={`url(#${clipId})`}>
          <g data-timeline-layer="" style={{ transformOrigin: "0 0" }}>
            {showStages && bands.map((band, index) => {
              const width = x(bands[index + 1]?.at ?? end) - x(band.at);
              if (width <= 0) return null;
              const color = colors[band.stage];
              return <g key={index}>
                <rect x={x(band.at)} y={top - 8} width={width} height={bottom - top + 8}
                  fill={color} fillOpacity=".065" />
                {width >= 76 && band.stage !== "fault" && band.stage !== "validation_wait" && <g>
                  <rect x={x(band.at) + width / 2 - 36} y={top - 8} width="72" height="16" rx="8" fill="white" />
                  <text x={x(band.at) + width / 2} y={top + 3.5} textAnchor="middle" fontSize="10"
                    fontWeight="700" fill={color}>{stageLabels[band.stage]}</text>
                </g>}
              </g>;
            })}
            {showStages && visibleEvents.map(event => {
              const at = Date.parse(event.at);
              const position = x(at);
              const showMarker = event.stage === "fault" || event.stage === "validation_wait";
              const markerX = Math.min(Math.max(position, left + 38), right - 38);
              const markerY = top + (event.stage === "fault" ? 14 : 32);
              return <g key={event.at + event.label}>
                <line x1={position} x2={position} y1={top + 8} y2={bottom}
                  stroke={colors[event.stage]} strokeDasharray="3 4">
                  <title>{event.label} {clock(at)}</title>
                </line>
                {showMarker && <g role="img" aria-label={event.label}>
                  <circle cx={position} cy={markerY} r="3" fill={colors[event.stage]} />
                  <rect x={markerX - 36} y={markerY - 7} width="72" height="14" rx="7" fill="white" />
                  <text x={markerX} y={markerY + 3.5} textAnchor="middle"
                    fontSize="10" fontWeight="700" fill={colors[event.stage]}>{event.label}</text>
                </g>}
              </g>;
            })}
            {external ? supplierTraces() : trace()}
          </g>
          {limit != null && <line x1={left} x2={right} y1={y(limit)} y2={y(limit)}
            stroke={colors.fault} strokeDasharray="5 4" />}
        </g>
        {limit != null && <text x={right - 4} y={y(limit) - 5} textAnchor="end" fontWeight="700"
          fontSize="11" fill={colors.fault}>감지 기준 {limit.toLocaleString("ko-KR")} ms</text>}
        {ticks.map(level => <text key={level} x={left + plotWidth * level} y={height - 9}
          textAnchor={level === 0 ? "start" : level === 1 ? "end" : "middle"} fontSize="11" fill="var(--monitoring-muted)">
          {clock(start + (end - start) * level)}
        </text>)}
      </svg>
      {external && hasSamples && <ul aria-label="공급원별 최근 관측" className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
        {providerNames.map((name, index) => {
          const latest = latestProviders.find(provider => provider.name === name);
          const seenInRange = visibleProviders.some(point => point.providers?.some(provider => provider.name === name));
          if (!seenInRange) return null;
          return <li key={name} className="text-slate-700">
            <span style={{ color: providerColors[index % providerColors.length] }}>●</span>{" "}{name} ·{" "}
            {!latest ? "최근 관측 없음" : latest.valid ? <strong className="text-emerald-700">정상 응답</strong> :
              <strong className="text-rose-700">{providerFailures[latest.signal ?? ""] ?? "유효 응답 없음"}</strong>}
          </li>;
        })}
      </ul>}
      {!hasSamples && <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
        <p className="rounded-md bg-white/95 px-3 py-2 text-sm text-slate-600">
          {key === "db" && databasePoints
            ? "이 구간에 수집된 DB 관측값이 없습니다."
            : collectingFirstSample ? "첫 관측값 대기 중"
            : external ? "이 구간에 수집된 공급원 관측값이 없습니다."
            : idle ? "이 구간에 유입된 요청이 없습니다." : "표시할 관측값이 없습니다."}
        </p>
      </div>}
      </div>
    </div>;
  }

  return <section aria-label={title} className={`space-y-2.5 ${styles.palette}`}>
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
      {chart("사용자 요청량", "rps", trafficReadings ? "건" : "RPS")}
      {chart("외부 API 연결 상태", "provider", "ms")}
      {chart("사용자 응답 시간", "p95", "ms")}
      {chart("DB 응답 시간", "db", "ms")}
    </div>
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
      <ul aria-label="그래프 구간 범례" className="flex flex-wrap gap-x-3 gap-y-1">
        {(Object.keys(stageLabels) as (keyof typeof stageLabels)[]).filter(stage => !["injected", "threshold", "validation_wait", "warning_cleared", "ended"].includes(stage) || globalTimeline.bands.some(band => band.stage === stage))
          .map(stage => <li key={stage} style={{ color: colors[stage] }}>● {stageLabels[stage]}</li>)}
      </ul>
      <p role="status">{notice}{latest?.freshness && " · " + latest.freshness}</p>
    </div>
    <details className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm">
      <summary className="cursor-pointer font-semibold text-slate-700">
        서비스 응답 시간 상세
        {detectionLimit != null && <span className="ml-2 inline-flex flex-wrap items-center gap-2 text-xs font-normal">
          <span>{latencyFaultMetric === "db" ? "DB " : ""}P95 {detectionP95 == null ? "—" : detectionP95.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + " ms"} · 임계값 {detectionLimit.toLocaleString("ko-KR")} ms</span>
          <strong className={"rounded-full px-2 py-0.5 " + (overThreshold && serviceStage !== "ended"
            ? "bg-amber-100 text-amber-900" : "bg-slate-100 text-slate-700")}>{detectionText}</strong>
        </span>}
      </summary>
      <p className="mt-2 text-xs text-slate-600">{latencyFaultMetric === "db"
        ? "사용자 응답 시간에는 DB 조회 대기가 포함돼요. 캐시 적용 후에는 DB 조회보다 사용자 응답이 먼저 회복될 수 있어요."
        : "응답 시간은 위 그래프에서 같은 시간축으로 비교할 수 있어요."}</p>
    </details>
  </section>;
}
