"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { ResourceView, displayTime, panelClass, useAdminResource } from "../management/ManagementControls";
import styles from "./MonitoringCharts.module.css";

type Page<T> = { items: T[] };
type Count = { total: number };
type MetricPoint = {
  window_at: string;
  requests: number | null;
  response_p95_ms: number | null;
  server_error_rate: number | null;
  server_errors_by_feature: Record<string, number>;
  external_p95_ms: Record<string, number>;
  db_p95_ms: number | null;
};
type Metrics = {
  from: string;
  to: string;
  series: MetricPoint[];
};
type Report = { report_id: string; target_type: string; created_at: string };
type Activity = { record_id: string; kind: string; target: string; action: string; occurred_at: string };
type ProviderSnapshot = {
  sources: { source_id: string; name: string }[];
  recent_jobs: {
    job_id: string; source_id: string; status: string; started_at: string;
    ended_at: string | null; scanned: number; inserted: number; updated: number; rejected: number;
  }[];
};

const refreshMs = 10_000;
const ranges = [
  { minutes: 15, label: "15분" },
  { minutes: 60, label: "1시간" },
  { minutes: 180, label: "3시간" },
  { minutes: 1440, label: "1일" },
] as const;
type RangeMinutes = (typeof ranges)[number]["minutes"];
const number = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 1 });
const percent = new Intl.NumberFormat("ko-KR", { style: "percent", maximumFractionDigits: 1 });
const trendMetrics = [
  { key: "requests", label: "전체 요청량", unit: "건" },
  { key: "response_p95_ms", label: "사용자 응답 시간 P95", unit: " ms" },
  { key: "server_error_rate", label: "서버 오류율", unit: "%" },
  { key: "server_errors_by_feature", label: "기능별 서버 오류", unit: "건" },
  { key: "external_p95_ms", label: "외부 API 응답 시간 P95", unit: " ms" },
  { key: "db_p95_ms", label: "DB 응답 시간 P95", unit: " ms" },
] as const;
type TrendMetric = (typeof trendMetrics)[number];
const metricLabels: Record<string, string> = {
  accounts: "계정", assistant: "챗봇", chat: "채팅", community: "동행·커뮤니티", festivals: "축제",
  routes: "길찾기", other: "기타",
  kakao: "카카오 경로", kakao_places: "카카오 장소", tmap: "TMAP", tourapi: "TourAPI", kma: "기상청",
  seoul_crowd: "서울시 혼잡도", seoul_road: "서울시 도로", seoul_elevator: "지하철 승강기",
  seoul_subway: "지하철 막차", openai: "OpenAI", tago: "TAGO", visit_forecast: "관광 혼잡 예측",
};
const lineColors = ["var(--monitoring-emerald)", "var(--monitoring-blue)", "var(--monitoring-orange)", "var(--monitoring-violet)", "var(--monitoring-pink)", "var(--monitoring-cyan)", "var(--monitoring-series-slate)"];
const targets: Record<string, string> = {
  companion_post: "동행 모집글", chat_message: "채팅 메시지", chat_room: "채팅방", user: "회원",
};
const jobs: Record<string, string> = { running: "수집 중", success: "성공", partial: "부분 완료", failed: "실패" };
const activityKinds: Record<string, string> = {
  festival: "축제 변경", report: "신고 처리", chat_access: "채팅 열람", rag_document: "문서 검토", notice: "운영 공지",
};
const actions: Record<string, string> = {
  dismiss: "기각", hide_post: "모집글 숨김", hide_message: "메시지 숨김", close_room: "채팅방 닫기",
  block_user: "계정 정지", read_chat: "열람", approve: "승인", reject: "반려",
  supersede: "개정본으로 대체", create: "등록", update: "수정", title: "축제명 변경",
  review_status: "공개 상태 변경", published_at: "공개 시각 변경",
};

export function OperationsOverview() {
  const [minutes, setMinutes] = useState<RangeMinutes>(60);
  const [rangeClock, setRangeClock] = useState<number>();
  const [lastMetrics, setLastMetrics] = useState<{ minutes: RangeMinutes; data: Metrics }>();
  useEffect(() => {
    setRangeClock(Date.now());
    const timer = window.setInterval(() => setRangeClock(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const isDayRange = minutes === 1440;
  const from = rangeClock == null ? undefined : new Date(rangeClock - minutes * 60_000).toISOString();
  const to = isDayRange && rangeClock != null ? new Date(rangeClock).toISOString() : undefined;
  const metrics = useAdminResource<Metrics>(from ? "/admin/route-metrics" : null,
    { scope: "site", window: isDayRange ? "5m" : "10s", from, to }, isDayRange ? undefined : refreshMs);
  const metricData = metrics.result?.data;
  useEffect(() => {
    if (metricData) setLastMetrics({ minutes, data: metricData });
  }, [metricData, minutes]);
  const visibleMetrics = metrics.result ?? (lastMetrics?.minutes === minutes ? { data: lastMetrics.data } : undefined);
  const rangeLabel = ranges.find(range => range.minutes === minutes)?.label;
  const incidents = useAdminResource<Count>("/admin/incidents", { active_only: true, test_mode: false, page_size: 1 }, refreshMs);
  const review = useAdminResource<Count>("/admin/festivals/review-queue", { approval_status: "pending", page_size: 1 });
  const providers = useAdminResource<ProviderSnapshot>("/admin/providers");
  const activity = useAdminResource<Page<Activity>>("/admin/audit-logs", { page_size: 4 });

  return (
    <div className="space-y-8">
      <section aria-labelledby="operations-status" className="space-y-3">
        <SectionHeading id="operations-status" title="운영 상태" href="/admin/operations" link="복구 현황 상세" />
        <div className={panelClass}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-bold">최근 {rangeLabel} 사이트 운영 지표</h3>
            <div role="group" aria-label="운영 지표 조회 범위" className="flex flex-wrap gap-1">
              {ranges.map(range => (
                <button type="button" key={range.minutes} aria-pressed={range.minutes === minutes}
                  onClick={() => { setRangeClock(Date.now()); setMinutes(range.minutes); }}
                  className="rounded-lg border border-slate-200 px-3 py-1 text-xs font-semibold text-slate-700 aria-pressed:border-slate-800 aria-pressed:bg-slate-800 aria-pressed:text-white">
                  {range.label}
                </button>
              ))}
            </div>
            <ResourceView {...incidents}>{({ total }) => (
              <span className={total > 0
                ? "rounded-full bg-rose-50 px-3 py-1 text-sm font-bold text-rose-700"
                : "rounded-full bg-slate-100 px-3 py-1 text-sm font-semibold text-slate-700"}>
                {total > 0 ? `진행 중인 운영 사건 ${number.format(total)}건` : "진행 중인 운영 사건 없음"}
              </span>
            )}</ResourceView>
          </div>
          <ResourceView result={visibleMetrics} reload={metrics.reload}>{(data) => (
            <>
              <p className="mt-2 text-xs text-slate-600">
                {isDayRange ? "5분 구간 집계" : "10초 구간 집계"}
                {" · 점선은 관측 없음 · 조회 기준 "}{displayTime(data.to)}
              </p>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                {trendMetrics.map(metric => (
                  <TrendCard key={metric.key} metric={metric} data={data} bucketMs={isDayRange ? 300_000 : 10_000} />
                ))}
              </div>
            </>
          )}</ResourceView>
        </div>
      </section>

      <section aria-labelledby="operations-pending" className="space-y-3">
        <h2 id="operations-pending" className="text-lg font-black">처리 대기</h2>
        <div className="grid gap-3 lg:grid-cols-[1fr_2fr]">
          <div className={panelClass}>
            <PanelHeading title="축제 수집 검토 대기" href="/admin/festival-management" link="축제·행사 관리" />
            <ResourceView {...review}>{({ total }) => (
              <>
                <p className="text-2xl font-black">{number.format(total)}건</p>
                {total === 0 && <p className="text-sm text-slate-600">검토 대기 중인 축제가 없습니다.</p>}
              </>
            )}</ResourceView>
          </div>
          <div className={panelClass}>
            <PanelHeading title="미처리 신고" href="/admin/reports" link="신고 관리" />
            <div className="grid gap-4 sm:grid-cols-2">
              <ReportPreview status="received" title="접수" />
              <ReportPreview status="reviewing" title="검토 중" />
            </div>
          </div>
        </div>
      </section>

      <section aria-labelledby="operations-recent" className="space-y-3">
        <h2 id="operations-recent" className="text-lg font-black">최근 수집·활동</h2>
        <div className="grid gap-3 lg:grid-cols-2">
          <div className={panelClass}>
            <PanelHeading title="최근 수집 작업" href="/admin/api-management" link="수집·공급원 상세" />
            <ResourceView {...providers}>{({ recent_jobs, sources }) => (
              recent_jobs.length === 0 ? <p className="text-sm text-slate-600">저장된 수집 작업이 없습니다.</p> : (
                <ul className="divide-y divide-slate-100">
                  {recent_jobs.slice(0, 4).map(job => (
                    <li key={job.job_id} className="space-y-1 py-3 text-sm">
                      <div className="flex flex-wrap justify-between gap-1">
                        <span className="font-bold">{sources.find(source => source.source_id === job.source_id)?.name ?? job.source_id}</span>
                        <span className={job.status === "failed" ? "font-bold text-rose-700" : "font-semibold text-slate-700"}>{jobs[job.status] ?? job.status}</span>
                      </div>
                      <p className="text-xs text-slate-600">{job.ended_at ? "완료" : "시작"} {displayTime(job.ended_at ?? job.started_at)}</p>
                      <p className="text-xs text-slate-600">검사 {number.format(job.scanned)} · 등록 {number.format(job.inserted)} · 수정 {number.format(job.updated)} · 제외 {number.format(job.rejected)}</p>
                    </li>
                  ))}
                </ul>
              )
            )}</ResourceView>
          </div>
          <div className={panelClass}>
            <PanelHeading title="최근 관리자 활동" href="/admin/audit-logs" link="관리자 활동 기록" />
            <ResourceView {...activity}>{({ items }) => (
              items.length === 0 ? <p className="text-sm text-slate-600">기록된 관리자 활동이 없습니다.</p> : (
                <ul className="divide-y divide-slate-100">
                  {items.map(item => (
                    <li key={item.record_id} className="space-y-1 py-3 text-sm">
                      <p className="font-bold">{activityKinds[item.kind] ?? item.kind} · {actions[item.action] ?? item.action}</p>
                      <p className="break-all text-xs text-slate-600">{displayTime(item.occurred_at)} · {item.target}</p>
                    </li>
                  ))}
                </ul>
              )
            )}</ResourceView>
          </div>
        </div>
      </section>
    </div>
  );
}

function ReportPreview({ status, title }: { status: "received" | "reviewing"; title: string }) {
  const resource = useAdminResource<Page<Report>>("/admin/reports", { status });
  return (
    <div className="min-w-0 space-y-2">
      <h4 className="text-sm font-semibold">{title}</h4>
      <ResourceView {...resource}>{({ items }) => (
        items.length === 0 ? <p className="text-sm text-slate-600">해당 신고가 없습니다.</p> : (
          <ul aria-label={title + " 신고 미리보기"} className="divide-y divide-slate-100">
            {items.slice(0, 3).map(report => (
              <li key={report.report_id} className="space-y-1 py-2 text-sm">
                <p className="font-semibold">{targets[report.target_type] ?? report.target_type} · {displayTime(report.created_at)}</p>
                <p className="break-all text-xs text-slate-600">{report.report_id}</p>
              </li>
            ))}
          </ul>
        )
      )}</ResourceView>
    </div>
  );
}

type Sample = { time: number; value: number };

function seriesFor(metric: TrendMetric, points: MetricPoint[]) {
  const grouped = new Map<string, Sample[]>();
  for (const point of points) {
    const time = Date.parse(point.window_at);
    const value = point[metric.key];
    if (!Number.isFinite(time) || value == null) continue;
    const values = typeof value === "number" ? [[metric.key, value] as const] : Object.entries(value);
    for (const [key, reading] of values) {
      if (!Number.isFinite(reading)) continue;
      const samples = grouped.get(key) ?? [];
      samples.push({ time, value: reading });
      grouped.set(key, samples);
    }
  }
  if (metric.key === "server_errors_by_feature" && grouped.size > 0) {
    const active = [...grouped].filter(([, samples]) => samples.some(sample => sample.value > 0));
    // Preserve a visible zero line when requests were observed and none had server errors.
    if (active.length === 0) return [[metric.key, grouped.values().next().value ?? []] as const];
    return active;
  }
  return [...grouped];
}

function TrendCard({ metric, data, bucketMs }: { metric: TrendMetric; data: Metrics; bucketMs: number }) {
  const start = Date.parse(data.from);
  const end = Date.parse(data.to);
  const series = seriesFor(metric, data.series);
  const breakdown = metric.key === "server_errors_by_feature";
  const external = metric.key === "external_p95_ms";
  const latest = series.flatMap(([, samples]) => samples.slice(-1)).sort((a, b) => a.time - b.time).at(-1);
  const count = breakdown ? series.reduce((total, [, samples]) => total + samples.reduce((sum, sample) => sum + sample.value, 0), 0) : null;
  const error = breakdown ? (count ?? 0) > 0 : metric.key === "server_error_rate" && (latest?.value ?? 0) > 0;
  const high = metric.key === "server_error_rate" ? 1 : Math.max(1, ...series.flatMap(([, samples]) => samples.map(sample => sample.value))) * 1.08;
  const x = (time: number) => 6 + 308 * Math.max(0, Math.min(1, (time - start) / Math.max(1, end - start)));
  const y = (value: number) => 60 - 52 * value / high;
  const format = (value: number) => metric.key === "server_error_rate" ? percent.format(value) : number.format(value) + metric.unit;
  const headline = !latest ? "—" : external ? `${number.format(series.length)}개 공급원` : format(count ?? latest.value);

  return (
    <div className={`min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm ${styles.palette}`}>
      <h4 className="text-sm font-semibold text-slate-700">{metric.label}</h4>
      <p className={`mt-1 text-2xl font-black tabular-nums ${error ? "text-rose-700" : "text-slate-900"}`}>{headline}</p>
      <div className="relative my-2">
        <svg viewBox="0 0 320 68" preserveAspectRatio="none" role="img" aria-label={`${metric.label} 추이`} className="h-16 w-full">
          {[8, 34, 60].map(level => <line key={level} x1="6" x2="314" y1={level} y2={level} stroke="var(--monitoring-grid)" />)}
          {series.map(([key, samples], index) => {
            const color = breakdown || external ? lineColors[index % lineColors.length] : error ? "var(--monitoring-rose)" : lineColors[0];
            const observed: string[] = [];
            const gaps: string[] = [];
            const markers: Sample[] = [];
            samples.forEach((sample, sampleIndex) => {
              const previous = samples[sampleIndex - 1];
              const next = samples[sampleIndex + 1];
              const position = `${x(sample.time)} ${y(sample.value)}`;
              const adjacent = previous != null && sample.time - previous.time <= bucketMs;
              observed.push(`${adjacent ? "L" : "M"} ${position}`);
              if (previous && !adjacent) gaps.push(`M ${x(previous.time)} ${y(previous.value)} L ${position}`);
              if (!next || (!adjacent && next.time - sample.time > bucketMs)) markers.push(sample);
            });
            return <g key={key}>
              {gaps.length > 0 && <path d={gaps.join(" ")} fill="none" stroke={color} strokeOpacity=".5" strokeWidth="1.5"
                strokeDasharray="4 4" vectorEffect="non-scaling-stroke"><title>관측 없음</title></path>}
              <path d={observed.join(" ")} fill="none" stroke={color} strokeWidth="2"
                strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
              {markers.map(({ time, value }) => <circle key={time} cx={x(time)} cy={y(value)} r="2.8" fill={color}>
                <title>{metricLabels[key] ?? metric.label} · {displayTime(new Date(time).toISOString())} · {format(value)}</title>
              </circle>)}
            </g>;
          })}
        </svg>
        {!latest && <span className="absolute inset-0 m-auto h-fit w-fit rounded bg-white/95 px-2 py-1 text-xs text-slate-600">이 기간에 관측값 없음</span>}
      </div>
      {(external || (breakdown && error)) && series.length > 0 && (
        <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600">
          {series.map(([key, samples], index) => (
            <li key={key}><span style={{ color: lineColors[index % lineColors.length] }}>●</span>{" "}
              {metricLabels[key] ?? key} · {format(breakdown
                ? samples.reduce((sum, sample) => sum + sample.value, 0) : samples.at(-1)?.value ?? 0)}
            </li>
          ))}
        </ul>
      )}
      {latest && !external && !breakdown && <p className="text-xs text-slate-600">최근 표본 · {displayTime(new Date(latest.time).toISOString())}</p>}
      {breakdown && latest && !error && <p className="text-xs text-slate-600">이 기간에 서버 오류 없음</p>}
    </div>
  );
}

function TitleWithLink({ children, href, link }: { children: ReactNode; href: string; link: string }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      {children}
      <Link href={href} className="text-sm font-semibold text-rose-700 underline">{link}</Link>
    </div>
  );
}

function SectionHeading({ id, title, href, link }: { id: string; title: string; href: string; link: string }) {
  return <TitleWithLink href={href} link={link}><h2 id={id} className="text-lg font-black">{title}</h2></TitleWithLink>;
}

function PanelHeading({ title, href, link }: { title: string; href: string; link: string }) {
  return <TitleWithLink href={href} link={link}><h3 className="font-bold">{title}</h3></TitleWithLink>;
}
