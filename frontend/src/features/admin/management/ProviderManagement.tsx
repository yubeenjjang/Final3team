"use client";

import Link from "next/link";
import { ManagementScreen, ResourceView, displayTime, panelClass, useAdminResource } from "./ManagementControls";

type Source = { source_id: string; name: string; status: string; is_realtime: boolean; last_success_at: string | null };
type Quota = { provider: string; used: number; limit: number; remaining: number };
type Job = {
  job_id: string; source_id: string; status: string; started_at: string; ended_at: string | null;
  scanned: number; inserted: number; updated: number; rejected: number; issues: { stage: string; code: string }[];
};
type Snapshot = { sources: Source[]; quotas: Quota[]; unavailable_quota_groups: string[]; recent_jobs: Job[] };
const sourceStatus: Record<string, string> = { planned: "예정", key_issued: "키 발급", verified: "검증됨", disabled: "중지" };
const jobStatus: Record<string, string> = { running: "수집 중", success: "성공", partial: "부분 완료", failed: "실패" };
const quotaGroups: Record<string, string> = { route: "길찾기", crowd: "혼잡도", festival_info: "축제 정보" };

export function ProviderOverviewCard() {
  const resource = useAdminResource<Snapshot>("/admin/providers");
  return (
    <section className={panelClass}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold">외부 API 현황</h2>
        <Link href="/admin/api-management" className="text-sm font-semibold text-rose-700 underline">공급원·수집 내역 보기</Link>
      </div>
      <ResourceView {...resource}>{({ sources, recent_jobs, quotas }) => (
        <dl className="grid gap-3 text-sm sm:grid-cols-3">
          <div><dt className="text-slate-600">등록 공급원</dt><dd className="font-bold">{sources.length}개</dd></div>
          <div><dt className="text-slate-600">최근 수집</dt><dd className="font-bold">{recent_jobs[0] ? jobStatus[recent_jobs[0].status] : "기록 없음"}</dd></div>
          <div><dt className="text-slate-600">오늘 한도 소진</dt><dd className="font-bold">{quotas.length ? `${quotas.filter(item => item.remaining === 0).length}개` : "자료 없음"}</dd></div>
        </dl>
      )}</ResourceView>
    </section>
  );
}

export function ProviderManagement() {
  const resource = useAdminResource<Snapshot>("/admin/providers");
  return (
    <ManagementScreen title="외부 API 현황">
      <ResourceView {...resource}>{({ sources, quotas, unavailable_quota_groups, recent_jobs }) => <>
        <section className={panelClass}>
          <h2 className="text-lg font-bold">공급원 상태</h2>
          {sources.length === 0 && <p className="text-sm">등록된 공급원이 없습니다.</p>}
          <ul className="divide-y divide-slate-100">
            {sources.map(source => <li key={source.source_id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
              <span className="font-semibold">{source.name} · {sourceStatus[source.status] ?? source.status}</span>
              <span className="text-slate-600">{source.is_realtime ? "실시간" : "정기 수집"} · 마지막 성공 {displayTime(source.last_success_at)}</span>
            </li>)}
          </ul>
        </section>
        <section className={panelClass}>
          <h2 className="text-lg font-bold">오늘 호출량</h2>
          {!!unavailable_quota_groups.length && <p role="status" className="text-sm text-amber-800">
            사용량 조회 불가: {unavailable_quota_groups.map(group => quotaGroups[group] ?? group).join(", ")}
          </p>}
          {quotas.length === 0 && <p className="text-sm">표시할 사용량이 없습니다.</p>}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {quotas.map(quota => <div key={quota.provider} className="rounded-lg border border-slate-200 p-3 text-sm">
              <p className="font-semibold">{quota.provider}</p>
              <p className="mt-1 text-slate-600">사용 {quota.used.toLocaleString()} / 한도 {quota.limit.toLocaleString()} · 잔여 {quota.remaining.toLocaleString()}</p>
            </div>)}
          </div>
        </section>
        <section className={panelClass}>
          <h2 className="text-lg font-bold">최근 수집 작업</h2>
          {recent_jobs.length === 0 && <p className="text-sm">저장된 수집 작업이 없습니다.</p>}
          <ul className="divide-y divide-slate-100">
            {recent_jobs.map(job => <li key={job.job_id} className="space-y-1 py-3 text-sm">
              <p className="font-semibold">{job.source_id} · {jobStatus[job.status] ?? job.status}</p>
              <p className="text-slate-600">{displayTime(job.started_at)} ~ {displayTime(job.ended_at)}</p>
              <p>검사 {job.scanned} · 등록 {job.inserted} · 수정 {job.updated} · 제외 {job.rejected}</p>
              {!!job.issues.length && <ul className="text-rose-700">{job.issues.map((issue, index) => <li key={index}>{issue.stage} · {issue.code}</li>)}</ul>}
            </li>)}
          </ul>
        </section>
      </>}</ResourceView>
    </ManagementScreen>
  );
}
