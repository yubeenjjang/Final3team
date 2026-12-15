"use client";

import { useState, type FormEvent } from "react";
import {
  Pagination, ResourceView, displayTime, inputClass, panelClass, secondaryButton, useAdminResource,
} from "../management/ManagementControls";

const states: Record<string, string> = {
  open: "감지", diagnosing: "진단 중", recovering: "복구 중", validating: "재검증 중", closed: "종료",
};
const domains: Record<string, string> = {
  internal_route: "경로 처리", route_upstream: "외부 경로 공급원", agent: "에이전트",
  crowd_upstream: "외부 혼잡도 공급원", ingestion: "데이터 수집",
};
const outcomes: Record<string, string> = {
  normal_recovered: "정상 복구", valid_cache: "유효 캐시", alternate_source: "대체 공급원",
  degraded: "제한 운영", unresolved: "미해결",
};
const actions: Record<string, string> = {
  singleflight_enable: "동일 요청 병합", bounded_queue_adjust: "동시 처리 제한", valid_cache_serve: "유효 캐시 제공",
  fallback_provider_switch: "대체 공급원 전환", safe_degrade: "제한 운영", rollback: "원복",
};
const validations: Record<string, string> = { pending: "대기", improved: "개선", no_effect: "영향 없음", worse: "악화" };
const eventLabels: Record<string, string> = {
  detected: "장애 감지", diagnosis_recorded: "진단 저장", reserved: "복구 조치 예약",
  claimed: "실행기 배정", applied: "복구 적용", validated: "재검증 완료",
  disabled: "조치 해제", closed: "사건 종료",
};
const agentNames: Record<string, string> = { diagnosis: "Diagnosis · 진단", recovery: "Recovery · 복구 판단" };

type Incident = {
  incident_id: string; status: string; failure_domain: string; detection_rule: string; detected_at: string;
  closed_at: string | null; test_mode: boolean; final_mode: string | null; mttr_s: number | null;
};
type Metrics = {
  to: string;
  summary: { p95_ms: number | null; offered_requests: number | null; valid_route_rate: number | null };
  series: { window_at: string; queue_depth_max: number | null }[];
};
type IncidentDetails = Omit<Incident, "mttr_s"> & {
  metrics_before: Metrics["summary"];
  metrics_after: Metrics["summary"] | null;
  detection: { sample_count?: number; threshold_exceeded_for_s?: number; evidence_refs?: string[] } | null;
  diagnosis: { agent_run_id?: string | null; hypotheses?: unknown[]; evidence_refs?: string[] } | null;
  recovery_plans: {
    plan_id: string; action: string | null; policy_verdict: string; agent_run_id: string | null;
    reasons: string[];
  }[];
  recovery_attempts: {
    attempt_id: string; action: string; validation_result: string; validated_at: string | null;
    rollback_reason: string | null;
  }[];
  status_history: { from: string | null; to: string; at: string; note: string | null }[];
  agent_runs: { agent_run_id: string; agent_name: string; status: string; model?: string | null }[];
};
type IncidentPage = { items: Incident[]; total: number; page_size: number };
const refreshMs = 10000;

function label(value: string | null | undefined, names: Record<string, string>) {
  return value ? names[value] ?? value : "—";
}

export function RecoveryMonitoring() {
  const metrics = useAdminResource<Metrics>("/admin/route-metrics", { phase: "live", window: "1m" }, refreshMs);
  return (
    <div className="space-y-4">
      <h1 className="text-3xl font-black">실시간 복구 현황</h1>
      <section className={panelClass}>
        <h2 className="text-lg font-bold">최근 15분 경로 지표</h2>
        <ResourceView {...metrics}>{({ series, summary, to }) => <>
          {series.length ? <dl className="grid grid-cols-2 gap-3 text-sm lg:grid-cols-4">
            <div><dt>요청 수</dt><dd className="font-bold">{summary.offered_requests ?? "—"}</dd></div>
            <div><dt>구간 최대 p95</dt><dd className="font-bold">{summary.p95_ms == null ? "—" : `${summary.p95_ms} ms`}</dd></div>
            <div><dt>유효 경로 응답률</dt><dd className="font-bold">{summary.valid_route_rate == null ? "—" : `${(summary.valid_route_rate * 100).toFixed(1)}%`}</dd></div>
            <div><dt>최근 대기열 최대</dt><dd className="font-bold">{series.at(-1)?.queue_depth_max ?? "—"}</dd></div>
          </dl> : <p className="text-sm text-slate-600">최근 15분 동안 저장된 경로 지표가 없습니다.</p>}
          <p className="text-xs text-slate-600">마지막 조회 {displayTime(to)} · 10초마다 갱신</p>
        </>}</ResourceView>
      </section>
      <IncidentList live />
    </div>
  );
}

function dayBoundary(value: FormDataEntryValue | null, end = false) {
  if (!value) return undefined;
  return `${value}T${end ? "23:59:59.999" : "00:00:00"}+09:00`;
}

export function IncidentList({ live = false }: { live?: boolean }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<Record<string, string | undefined>>({});
  const list = useAdminResource<IncidentPage>("/admin/incidents", {
    ...filters, page, active_only: live, test_mode: live ? false : undefined,
  }, live ? refreshMs : undefined);
  const detail = useAdminResource<IncidentDetails>(
    selected ? `/admin/incidents/${encodeURIComponent(selected)}` : null, undefined, live ? refreshMs : undefined,
  );

  function filter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setSelected(null);
    setPage(1);
    setFilters({
      failure_domain: String(data.get("domain")) || undefined,
      test_mode: String(data.get("mode")) || undefined,
      from: dayBoundary(data.get("from")),
      to: dayBoundary(data.get("to"), true),
    });
  }

  return (
    <section className={panelClass}>
      <h2 className="text-lg font-bold">{live ? "진행 중인 운영 사건" : "운영·시험 복구 기록"}</h2>
      {!live && <form onSubmit={filter} className="flex flex-wrap items-end gap-2">
        <label className="grid gap-1 text-sm">감지 영역<select name="domain" className={inputClass}>
          <option value="">전체</option>
          {Object.entries(domains).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
        </select></label>
        <label className="grid gap-1 text-sm">구분<select name="mode" className={inputClass}>
          <option value="">전체</option><option value="false">운영</option><option value="true">시험</option>
        </select></label>
        <label className="grid gap-1 text-sm">시작일<input type="date" name="from" className={inputClass} /></label>
        <label className="grid gap-1 text-sm">종료일<input type="date" name="to" className={inputClass} /></label>
        <button type="submit" className={secondaryButton}>조회</button>
      </form>}
      <ResourceView {...list}>{({ items, total, page_size }) => (
        <>
          {items.length === 0 && <p className="text-sm text-slate-600">{live ? "최근 7일 동안 발생한 진행 중인 운영 사건이 없습니다." : "조회된 복구 사건이 없습니다."}</p>}
          <ul className="divide-y divide-slate-100">
            {items.map(item => <li key={item.incident_id} className="flex flex-wrap items-center justify-between gap-2 py-3">
              <div>
                <p className="font-semibold">{label(item.failure_domain, domains)} · {label(item.status, states)}{item.test_mode && " · 시험"}</p>
                <p className="text-sm text-slate-600">{displayTime(item.detected_at)} · {item.incident_id}</p>
                {item.final_mode && <p className="text-sm">{label(item.final_mode, outcomes)}{item.mttr_s !== null && ` · ${item.mttr_s}초`}</p>}
              </div>
              <button type="button" className={secondaryButton} aria-pressed={selected === item.incident_id} onClick={() => setSelected(item.incident_id)}>상세</button>
            </li>)}
          </ul>
          {total > page_size && <Pagination page={page} hasNext={page * page_size < total}
            onChange={next => { setSelected(null); setPage(next); }} />}
        </>
      )}</ResourceView>
      {selected && <div className="space-y-3 rounded-xl bg-slate-50 p-4">
        <ResourceView {...detail}>{incident => <IncidentDetail incident={incident} />}</ResourceView>
      </div>}
    </section>
  );
}

function IncidentDetail({ incident }: { incident: IncidentDetails }) {
  const hypotheses = (incident.diagnosis?.hypotheses ?? []).filter((item): item is string => typeof item === "string");
  return (
    <section aria-label="사건 상세" className="space-y-3">
      <h3 className="font-bold">{label(incident.failure_domain, domains)} · {label(incident.status, states)}{incident.test_mode && " · 시험 사건"}</h3>
      <p className="break-all text-sm">사건 ID {incident.incident_id}</p>
      {incident.final_mode && <p className="text-sm font-semibold">최종 결과 {label(incident.final_mode, outcomes)}</p>}
      <h4 className="text-sm font-bold">감지 근거</h4>
      <p className="text-sm">{incident.detection_rule}</p>
      {incident.detection && (
        <p className="text-sm">완료 표본 {incident.detection.sample_count ?? "—"}건 · 기준 초과 {incident.detection.threshold_exceeded_for_s ?? "—"}초 · 근거 지표 {incident.detection.evidence_refs?.length ?? 0}개</p>
      )}
      <div className="grid gap-2 text-sm sm:grid-cols-2">
        <p>감지 {displayTime(incident.detected_at)}</p>
        <p>종료 {displayTime(incident.closed_at)}</p>
        <p>복구 전 p95 {incident.metrics_before.p95_ms == null ? "—" : `${incident.metrics_before.p95_ms} ms`}</p>
        <p>복구 후 p95 {incident.metrics_after?.p95_ms == null ? "—" : `${incident.metrics_after.p95_ms} ms`}</p>
      </div>
      <h4 className="text-sm font-bold">Diagnosis · 진단 결과</h4>
      {incident.diagnosis ? (
        <div className="space-y-1 text-sm">
          {hypotheses.length > 0 && <ul className="list-inside list-disc">{hypotheses.map((item, index) => <li key={index}>{item}</li>)}</ul>}
          <p className="break-all">실행 ID {incident.diagnosis.agent_run_id ?? "—"} · 근거 지표 {incident.diagnosis.evidence_refs?.length ?? 0}개</p>
        </div>
      ) : <p className="text-sm text-slate-600">저장된 진단이 없습니다.</p>}
      <h4 className="text-sm font-bold">Recovery · 복구 계획</h4>
      {incident.recovery_plans.length ? (
        <ul className="space-y-2 text-sm">
          {incident.recovery_plans.map(plan => (
            <li key={plan.plan_id} className="space-y-1">
              <p>{label(plan.action, actions)} · 정책 판정 {plan.policy_verdict === "allowed" ? "허용" : plan.policy_verdict}</p>
              {plan.reasons.length > 0 && <p>{plan.reasons.join(" · ")}</p>}
              <p className="break-all">실행 ID {plan.agent_run_id ?? "—"} · 계획 ID {plan.plan_id}</p>
            </li>
          ))}
        </ul>
      ) : <p className="text-sm text-slate-600">저장된 복구 계획이 없습니다.</p>}
      <h4 className="text-sm font-bold">상태 변화</h4>
      <ol className="space-y-1 text-sm">
        {incident.status_history.map((event, index) => <li key={index}>
          {displayTime(event.at)} · {label(event.to, states)}{event.note && ` · ${label(event.note, eventLabels)}`}
        </li>)}
      </ol>
      <h4 className="text-sm font-bold">복구 조치 및 재검증</h4>
      {incident.recovery_attempts.length ? <ul className="space-y-1 text-sm">
        {incident.recovery_attempts.map(attempt => <li key={attempt.attempt_id}>
          {label(attempt.action, actions)} · {label(attempt.validation_result, validations)}
          {attempt.validated_at && ` · ${displayTime(attempt.validated_at)}`}
          {attempt.rollback_reason && ` · 원복: ${attempt.rollback_reason}`}
        </li>)}
      </ul> : <p className="text-sm text-slate-600">기록된 복구 조치가 없습니다.</p>}
      {!!incident.agent_runs.length && <>
        <h4 className="text-sm font-bold">에이전트 실행</h4>
        <ul className="text-sm">{incident.agent_runs.map(run => <li key={run.agent_run_id}>{label(run.agent_name, agentNames)} · {run.status}{run.model && " · " + run.model}</li>)}</ul>
      </>}
    </section>
  );
}
