"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { ResourceView, displayTime, panelClass, useAdminResource } from "../management/ManagementControls";

type Page<T> = { items: T[] };
type Count = { total: number };
type MetricSummary = {
  offered_requests: number | null;
  p95_ms: number | null;
  valid_route_rate: number | null;
};
type Metrics = {
  to: string;
  summary: MetricSummary;
  series: { is_mock: boolean }[];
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
const number = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 1 });
const percent = new Intl.NumberFormat("ko-KR", { style: "percent", maximumFractionDigits: 1 });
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
  const metrics = useAdminResource<Metrics>("/admin/route-metrics", { phase: "live", window: "1m" }, refreshMs);
  const incidents = useAdminResource<Count>("/admin/incidents", { active_only: true, test_mode: false, page_size: 1 }, refreshMs);
  const review = useAdminResource<Count>("/admin/festivals/review-queue", { approval_status: "pending", page_size: 1 });
  const providers = useAdminResource<ProviderSnapshot>("/admin/providers");
  const activity = useAdminResource<Page<Activity>>("/admin/audit-logs", { page_size: 4 });

  return (
    <div className="space-y-8">
      <section aria-labelledby="operations-status" className="space-y-3">
        <SectionHeading id="operations-status" title="운영 상태" href="/admin/operations" link="복구 현황 상세" />
        <div className="grid gap-3 lg:grid-cols-[1fr_2fr]">
          <div className={panelClass}>
            <h3 className="font-bold">진행 중인 운영 사건</h3>
            <ResourceView {...incidents}>{({ total }) => (
              <>
                <p className="text-2xl font-black">{number.format(total)}건</p>
                <p className="text-sm text-slate-600">{total === 0 ? "최근 7일 내 진행 중인 사건이 없습니다." : "최근 7일 내 감지된 미종료 사건입니다."}</p>
              </>
            )}</ResourceView>
          </div>
          <div className={panelClass}>
            <h3 className="font-bold">최근 15분 경로 지표</h3>
            <ResourceView {...metrics}>{({ series, summary, to }) => (
              <>
                {series.length === 0 ? <p className="text-sm text-slate-600">최근 15분 동안 저장된 경로 지표가 없습니다.</p> : (
                  <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                    <Metric label="요청 수" value={summary.offered_requests === null ? "—" : number.format(summary.offered_requests) + "건"} />
                    <Metric label="구간 최대 p95" value={summary.p95_ms === null ? "—" : number.format(summary.p95_ms) + " ms"} />
                    <Metric label="유효 경로 응답률" value={summary.valid_route_rate === null ? "—" : percent.format(summary.valid_route_rate)} />
                  </dl>
                )}
                {series.some(point => point.is_mock) && <p className="text-xs font-semibold text-amber-800">모의 경로 지표가 포함되어 있습니다.</p>}
                <p className="text-xs text-slate-600">마지막 조회 {displayTime(to)} · 10초마다 갱신</p>
              </>
            )}</ResourceView>
          </div>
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

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-sm text-slate-600">{label}</dt>
      <dd className="mt-1 text-xl font-black">{value}</dd>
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
