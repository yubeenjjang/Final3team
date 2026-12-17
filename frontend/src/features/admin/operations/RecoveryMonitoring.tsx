"use client";

import { useEffect, useState, type FormEvent } from "react";
import { apiPost } from "@/lib/api/client";
import dashboardStyles from "./Dashboard.module.css";
import {
  Pagination, ResourceView, displayTime, errorMessage, inputClass, panelClass, secondaryButton, useAdminResource,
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
  bounded_retry: "제한적 재시도", circuit_breaker: "실패 호출 차단",
  fallback_provider_switch: "대체 공급원 전환", safe_degrade: "제한 운영", rollback: "원복",
};
const validations: Record<string, string> = { pending: "대기", improved: "개선", no_effect: "영향 없음", worse: "악화" };
const eventLabels: Record<string, string> = {
  detected: "장애 감지", diagnosis_recorded: "진단 저장", reserved: "복구 조치 예약",
  claimed: "실행기 배정", applied: "복구 적용", validated: "재검증 완료",
  disabled: "조치 해제", closed: "사건 종료",
  injection_released_manual: "강제 중단으로 장애 해제",
  injection_released_automatic: "제한 시간 만료로 장애 자동 해제",
  injection_released_completed: "시험 완료로 장애 해제",
  injection_released_failed: "실행 오류로 장애 해제",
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
  metrics_before: Metrics["summary"] & { early_warning?: EarlyWarning };
  metrics_after: (Metrics["summary"] & { action_counts?: ActionCounts }) | null;
  detection: { sample_count?: number; threshold_exceeded_for_s?: number; evidence_refs?: string[];
    failures?: Record<string, number>; route_p95_ms?: number | null } | null;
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
      <LocalRecoveryTrialCard />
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


type ActionCounts = Partial<Record<"retry_calls" | "blocked_calls" | "half_open_probes" | "half_open_failures", number>>;
type EarlyWarning = { at: string; from_p95_ms?: number; p95_ms?: number; signal?: string; lead_seconds?: number };
type TrialPoint = { at: string; phase: "fault" | "after_action"; p95_ms: number | null;
  valid_rate: number; provider_calls: number; peak: number; signal?: string | null; action_counts?: ActionCounts };
type TrialState = {
  available: boolean;
  model_available: boolean;
  trial: {
    trial_id: string;
    status: "running" | "completed" | "failed" | "stopped" | "expired";
    scenario: keyof typeof faultTypes;
    judge_mode: "rules" | "model";
    incident_id: string | null;
    observed_windows: number;
    required_windows: number;
    validation_windows: number;
    threshold_ms: number;
    early_warning?: EarlyWarning | null;
    warning_only?: boolean;
    skip_warning?: boolean;
    warning_cleared?: boolean;
    recovery_hold?: string | null;
    expires_at: string | null;
    released_at: string | null;
    release_reason: "manual" | "automatic" | "completed" | "failed" | null;
    series: TrialPoint[];
  } | null;
};
const trialPath = "/admin/operations/local-recovery-trial";
const trialFlows = { warning: "조짐 후 정상화", full: "조짐 후 장애 발생", sudden: "조짐 없이 장애 발생" };
const trialSteps = [
  { event: "detected", title: "장애 감지", owner: "Backend" },
  { event: "diagnosis_recorded", title: "원인 진단", owner: "Diagnosis" },
  { event: "reserved", title: "전략 선택", owner: "Recovery" },
  { event: "applied", title: "복구 실행", owner: "Executor" },
  { event: "validated", title: "복구 결과 검증", owner: "Backend" },
];
const recoveryHoldDescriptions: Record<string, string> = {
  model_deferred: "Recovery 모델이 복구 전략 제안을 보류했어요. 조치를 적용하지 않고 장애 주입을 해제했어요.",
  judge_unavailable: "Recovery 모델의 판단을 받지 못해 전략을 선택하지 못했어요.",
  cause_uncertain: "진단 근거로 원인을 확정하기 어려워 전략 선택을 보류했어요.",
  budget_exhausted: "복구를 예약할 수 있는 횟수나 동시 실행 한도에 도달했어요.",
};

const trialEndDescriptions = {
  manual: "관리자가 시험을 중단해 장애 주입을 해제했어요.",
  automatic: "최대 주입 시간이 지나 장애 주입을 자동으로 해제했어요.",
  completed: "재검증 결과를 저장하고 장애 주입을 해제했어요.",
  failed: "시험을 계속할 수 없어 장애 주입을 해제했어요. 마지막으로 확인된 단계와 이벤트 로그를 확인해 주세요.",
};

const scenarioPreviews = {
  A1: "같은 경로 요청이 몰릴 때 응답 지연이 커지는지 살펴봐요.",
  A2: "서로 다른 경로 요청이 한꺼번에 들어올 때 처리가 밀리는지 살펴봐요.",
  B1: "혼잡 API 연결이 끊겼을 때 저장된 혼잡 정보로 응답할 수 있는지 확인해요.",
  B2: "혼잡 API가 서버 오류를 반환할 때 제한적 재시도로 응답을 회복할 수 있는지 확인해요.",
  B3: "혼잡 API의 응답이 늦어질 때 다른 정보로 응답을 유지할 수 있는지 확인해요.",
  B4: "혼잡 API가 호출을 제한할 때 반복 호출을 줄이고 유효한 정보로 응답하는지 확인해요.",
  B5: "오래된 혼잡 정보가 들어올 때 최신성이 확인된 정보로 응답할 수 있는지 확인해요.",
  C: "귀가 요청 폭주와 혼잡 API 장애가 겹칠 때 두 기능의 응답을 확인해요.",
};

const faultTypes = {
  A1: "A-1. 동일 경로 요청 폭주", A2: "A-2. 서로 다른 경로 요청 폭주",
  B1: "B-1. 혼잡 API 연결 차단", B2: "B-2. 혼잡 API 서버 오류", B3: "B-3. 혼잡 API 응답 지연",
  B4: "B-4. 혼잡 API 호출 제한", B5: "B-5. 오래된 혼잡 데이터", C: "C. 요청 폭주와 API 장애",
};
const providerSignals: Record<string, string> = {
  connect: "연결 실패", server_error: "HTTP 500", timeout: "시간 초과",
  rate_limited: "HTTP 429", stale: "오래된 관측", unavailable: "혼잡 조회 불가", circuit_open: "공급원 호출 차단",
};
const strategies = [
  { title: "R1 중복 요청 병합", action: "singleflight_enable" },
  { title: "R2 동시 처리 제한", action: "bounded_queue_adjust" },
  { title: "R3 제한적 재시도", action: "bounded_retry" },
  { title: "R4 대체 데이터 활용", action: "valid_cache_serve" },
  { title: "R5 실패 호출 차단", action: "circuit_breaker" },
  { title: "R6 서비스 기능 축소", action: "safe_degrade" },
];
const releaseLabels = {
  manual: "강제 중단으로 해제", automatic: "제한 시간 만료로 자동 해제",
  completed: "시험 완료로 해제", failed: "실행 오류로 해제",
};
const trialEventLabels: Record<string, string> = {
  ...eventLabels, reserved: "복구 전략 선택 및 예약",
};

function LocalRecoveryTrialCard() {
  const trialResource = useAdminResource<TrialState>(trialPath, undefined, 1200);
  const [scenario, setScenario] = useState<keyof typeof faultTypes | "">("");
  const [startedTrial, setStartedTrial] = useState<TrialState["trial"]>(null);
  const latestTrial = trialResource.result?.data?.trial;
  const trial = startedTrial
    ? latestTrial?.trial_id === startedTrial.trial_id ? latestTrial : startedTrial
    : latestTrial?.status === "running" ? latestTrial : undefined;
  const displayedScenario = trial?.scenario ?? scenario;
  const detail = useAdminResource<IncidentDetails>(
    trial?.incident_id ? "/admin/incidents/" + encodeURIComponent(trial.incident_id) : null,
    undefined, 1200,
  );
  const incident = detail.result?.data?.incident_id === trial?.incident_id ? detail.result?.data : undefined;
  const [duration, setDuration] = useState(180);
  const [flow, setFlow] = useState<keyof typeof trialFlows>("full");
  const [busy, setBusy] = useState(false);
  const [showDetails, setShowDetails] = useState(false);
  const [error, setError] = useState("");
  const running = trial?.status === "running";
  const events = incident?.status_history ?? [];
  const finished = new Set(events.map(event => event.note));
  const recordedSteps = events.flatMap(event => {
    const step = trialSteps.find(item => item.event === event.note);
    return step ? [step] : [];
  }).filter((step, index, steps) => steps.findIndex(item => item.event === step.event) === index);
  const trialId = trial?.trial_id;
  const confirmedCount = recordedSteps.length;
  const [playback, setPlayback] = useState<{ id: string; count: number } | null>(null);
  const shownCount = playback?.id === trialId ? (playback?.count ?? 0) : 0;
  const catchingUp = shownCount < confirmedCount;
  const routeTrial = scenario === "A1" || scenario === "A2" || trial?.scenario === "A1" || trial?.scenario === "A2";
  const warningOnlyRequested = flow === "warning";
  const warningOnlyTrial = trial?.warning_only ?? warningOnlyRequested;
  const activeStep = recordedSteps[shownCount];
  useEffect(() => {
    if (!trialId || !catchingUp) return;
    const timer = window.setTimeout(() => {
      setPlayback({ id: trialId, count: shownCount + 1 });
    }, 2200);
    return () => window.clearTimeout(timer);
  }, [trialId, catchingUp, shownCount]);
  const plan = incident?.recovery_plans[0];
  const cacheRecovery = incident?.final_mode === "valid_cache";
  const diagnosisSummary = incident?.diagnosis?.hypotheses?.find((value): value is string => typeof value === "string");
  const series = trial?.series ?? [];
  const modelUnavailable = !warningOnlyRequested && trialResource.result?.data?.model_available !== true;
  const warning = trial?.early_warning;
  const recordedWarning = incident?.metrics_before.early_warning ?? warning;
  const observing = Boolean(running && !trial?.release_reason && !trial?.incident_id && !trial?.warning_cleared);
  const warningActive = observing && !trial?.skip_warning;
  const detectingSuddenFault = observing && trial?.skip_warning;
  // The current local trial measures two windows before evaluating the warning.
  const warningWindows = 2;
  const observedWarningWindows = Math.min(trial?.observed_windows ?? 0, warningWindows);
  const latest = series.at(-1);
  const before = series.filter(point => point.phase === "fault").at(-1);
  const after = series.filter(point => point.phase === "after_action").at(-1);
  const validationCount = series.filter(point => point.phase === "after_action").length;
  const validationResult = incident?.recovery_attempts.find(attempt => attempt.validated_at)?.validation_result;
  const order = plan?.action ? strategies.find(strategy => strategy.action === plan.action)?.title : undefined;

  async function perform(action: "start" | "stop") {
    if (action === "start" && (!scenario || running || busy || modelUnavailable)) return;
    setBusy(true);
    setError("");
    try {
      if (action === "start") {
        setShowDetails(false);
        const started = await apiPost<TrialState>(trialPath, { scenario, duration_s: duration, judge_mode: warningOnlyRequested ? "rules" : "model", warning_only: warningOnlyRequested, skip_warning: flow === "sudden" });
        setStartedTrial(started.trial);
      } else if (trial) {
        await apiPost(trialPath + "/" + encodeURIComponent(trial.trial_id) + "/stop", {});
      }
      trialResource.reload();
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4" aria-label="로컬 시험 장애">
      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className={panelClass}><dt>장애 주입 상태</dt><dd className="font-bold">{trial?.release_reason ? releaseLabels[trial.release_reason] : running ? "주입 중" : "대기 중"}</dd></div>
        <div className={panelClass}><dt>진행 중 시험 사건</dt><dd className="font-bold">{incident && incident.status !== "closed" ? "1건" : "0건"}</dd></div>
        <div className={panelClass}><dt>최근 시험 결과</dt><dd className="font-bold">{label(incident?.final_mode, outcomes)}</dd></div>
        <div className={panelClass}><dt>Agent 상태</dt><dd className="font-bold">{trial?.warning_cleared ? "조짐 해제" : warningActive ? warning ? "장애 조짐" : "조짐 관찰 중" : detectingSuddenFault ? "장애 감지 기준 확인 중" : activeStep ? activeStep.title : "대기 중"}</dd></div>
      </dl>

      <section aria-label="장애 주입 제어" className={panelClass}>
        <div className="flex flex-wrap justify-between gap-2">
          <h2 className="text-lg font-bold">장애 주입 제어</h2>
          <span className="text-xs font-semibold text-slate-600">격리 시험 환경</span>
        </div>
        <ResourceView {...trialResource}>{({ available }) => available ? (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4 xl:items-end">
            <label className="grid gap-1 text-sm font-semibold">장애 유형
              <select className={inputClass} disabled={busy || running} value={running ? displayedScenario : scenario}
                onChange={event => {
                  setScenario(event.target.value as keyof typeof faultTypes | "");
                  setStartedTrial(null);
                }}>
                <option value="" disabled>장애 유형을 선택하세요</option>
                {Object.entries(faultTypes).map(([value, title]) => <option key={value} value={value}>{title}</option>)}

              </select>
            </label>
            <label className="grid gap-1 text-sm font-semibold">최대 주입 시간
              <select className={inputClass} disabled={busy || running} value={duration} onChange={event => setDuration(Number(event.target.value))}>
                {[30, 90, 120, 180].map(seconds => <option key={seconds} value={seconds}>{seconds}초</option>)}
              </select>
            </label>
            <label className="grid gap-1 text-sm font-semibold">시험 흐름
              <select className={inputClass} disabled={busy || running}
                value={running ? trial?.warning_only ? "warning" : trial?.skip_warning ? "sudden" : "full" : flow}
                onChange={event => {
                  setFlow(event.target.value as keyof typeof trialFlows);
                  setStartedTrial(null);
                }}>
                {Object.entries(trialFlows).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
              </select>
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={secondaryButton} disabled={busy || running || !scenario || modelUnavailable}
                aria-describedby={modelUnavailable && !running ? "trial-model-unavailable" : undefined}
                onClick={() => void perform("start")}>장애 주입 시작</button>
              {modelUnavailable && !running && <p id="trial-model-unavailable" className="w-full text-sm text-amber-800">
                AI 모델 연결이 설정되지 않아 장애까지 진행할 수 없어요.
              </p>}
              {running && !trial.release_reason && <button type="button" className={secondaryButton} disabled={busy}
                onClick={() => void perform("stop")}>강제 중단</button>}
            </div>
          </div>
        ) : <p className="text-sm text-slate-600">로컬 시험이 비활성 상태입니다.</p>}</ResourceView>
        {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
        {trial && <p role="status" className="text-sm text-slate-700">
          {faultTypes[trial.scenario]} · {trial.judge_mode === "model" ? "실제 모델" : "관측 규칙"} · {trial.incident_id ? "사건 ID " + trial.incident_id : trial.warning_only ? trialFlows.warning : trial.skip_warning ? trialFlows.sudden : trialFlows.full}
          {trial.expires_at && running && !trial.release_reason && " · 해제 예정 " + displayTime(trial.expires_at)}
          {trial.released_at && " · 해제 " + displayTime(trial.released_at)}
        </p>}
      </section>

      <section aria-label="실시간 Agent 협업 흐름" className={panelClass}>
        <h2 className="text-lg font-bold">실시간 Agent 협업 흐름</h2>
        <ol aria-label="서버에 저장된 복구 단계" className={dashboardStyles.trialSteps + " !grid-cols-2 md:!grid-cols-3 xl:!grid-cols-6"}>
          {(() => {
            const leadSeconds = recordedWarning?.lead_seconds;
            const warningResult = trial?.warning_cleared ? "조짐 해제"
              : trial?.incident_id && !recordedWarning ? "조짐 관측 기록 없음"
                : warningOnlyTrial && trial?.release_reason && !recordedWarning ? "조짐 미관측"
                  : recordedWarning ? leadSeconds != null && trial?.incident_id ? `감지 ${leadSeconds}초 전 조짐 발견` : "조짐 발견"
                    : warningActive ? "조짐 관찰 중" : "대기";
            const warningRecorded = Boolean(recordedWarning || trial?.warning_cleared);
            return <li data-done={warningRecorded} className={warningActive ? "!border-amber-500 !bg-amber-50 !text-amber-900" : undefined}
              aria-current={warningActive ? "step" : undefined}>
              <strong>장애 조짐</strong><span>{recordedWarning?.signal ? label(recordedWarning.signal, providerSignals) : recordedWarning ? "응답 지연 증가 확인" : "장애 전 신호 관찰"}</span>
              <span>{warningResult}{warningActive && ` · 관측 구간 ${observedWarningWindows}/${warningWindows}`}</span>
            </li>;
          })()}
          {trialSteps.map(step => {
            const wasShown = recordedSteps.slice(0, shownCount).includes(step);
            const isDetecting = detectingSuddenFault && step.event === "detected";
            const isActive = !warningActive && (isDetecting || step === activeStep);
            const status = step.event === "reserved" && trial?.recovery_hold ? "선택 보류" : isDetecting ? "감지 기준 확인 중" : isActive ? "결과 확인" : wasShown ? "기록 완료"
              : warningOnlyTrial || (trial?.release_reason && !finished.has(step.event)) ? "미실행" : "대기";
            return <li key={step.event} aria-current={isActive ? "step" : undefined} data-done={wasShown}>
              <strong>{step.title}</strong><span>{step.owner}</span><span>{status}</span>
            </li>;
          })}
        </ol>
        {!trial && !scenario && <p className="text-sm text-slate-700">장애 유형을 선택하고 장애 주입 시작을 눌러 주세요.</p>}
        {!trial && scenario && <div className="rounded-lg bg-slate-50 p-4 text-sm text-slate-700" role="status">
          <p className="font-semibold">시험 시작 전 · {faultTypes[scenario]}</p>
          <p className="mt-1">{scenarioPreviews[scenario]}</p>
          <p className="mt-1">{flow === "sudden" ? "사전 관측 구간 없이 장애를 주입하고 감지 기준을 확인해요." : "장애 감지 전에 조짐이 나타나는지 먼저 살펴봐요."}</p>
        </div>}
        {warningActive && !warning && <p role="status" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
          조짐 관찰 중 · 관측 구간 {observedWarningWindows}/{warningWindows}.
          {observedWarningWindows === 0 ? " 첫 관측 구간을 측정하고 있어요."
            : observedWarningWindows < warningWindows ? " 첫 구간을 측정했어요. 다음 구간과 비교하고 있어요."
              : " 두 구간을 확인했어요. 장애 기준에 도달하는지 계속 관찰해요."}
        </p>}
        {warningActive && warning && <p role="status" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
          {warning.signal ? `${label(warning.signal, providerSignals)} 신호가 처음 관측됐어요.`
            : `응답 시간 p95가 ${formatLatency(warning.from_p95_ms)}에서 ${formatLatency(warning.p95_ms)}로 늘었어요.`}
          {trial?.warning_only ? " 시험 조건을 정상으로 돌린 뒤 조짐이 사라지는지 확인해요." : " 같은 문제가 계속되는지 살펴보고 장애 감지 기준을 충족하면 진단을 시작해요."}
        </p>}
        {trial && warningOnlyTrial && !warningActive && <p role="status" className="rounded-lg bg-slate-50 p-4 text-sm">
          {trial.warning_cleared ? "시험 조건을 정상으로 돌린 뒤 장애 조짐이 해제됐어요. 장애 사건과 복구 조치 없이 시험이 끝났어요."
            : trial.release_reason === "completed" ? recordedWarning
              ? "관찰을 마쳤지만 조짐이 해제됐는지는 확인하지 못했어요."
              : "관찰 구간에서 조짐이 확인되지 않아 시험을 마쳤어요."
              : trial.release_reason ? trialEndDescriptions[trial.release_reason] : "장애 조짐이 나타나는지 관찰하고 있어요."}
        </p>}
        {trial && !trial.warning_only && !warningActive && <div className="rounded-lg bg-slate-50 p-4 text-sm text-slate-700" role="status" aria-atomic="true">
          <p className="font-semibold text-slate-900">
            {activeStep ? activeStep.title : trial.release_reason === "completed" ? "시험 완료"
              : trial.release_reason ? "시험 종료" : trial.incident_id ? "서버 기록 대기" : "장애 감지 기준 확인 중"}
          </p>
          <p className="mt-1">
            {activeStep?.event === "detected" ? "관측 결과가 장애 감지 기준을 충족해 서버가 사건을 기록했어요."
              : activeStep?.event === "diagnosis_recorded" ? diagnosisSummary ?? "수집한 기록을 바탕으로 원인을 확인했어요."
              : activeStep?.event === "reserved" ? order ? order + " 전략을 선택했어요." : "복구 전략을 선택했어요."
              : activeStep?.event === "applied" ? "선택한 복구 방법을 시험 환경에 적용했어요."
              : activeStep?.event === "validated" ? validationResult
                ? "복구 후 재검증 결과는 ‘" + label(validationResult, validations) + "’이에요."
                : "서버에 재검증 결과가 기록됐어요."
              : trial.recovery_hold ? recoveryHoldDescriptions[trial.recovery_hold] ??
                "복구 전략이 정책 또는 응답 검증을 통과하지 못해 장애 주입을 해제했어요."
              : trial.release_reason ? trialEndDescriptions[trial.release_reason]
              : trial.incident_id ? "서버에 다음 단계가 기록되면 표시해요."
              : "요청 결과를 관찰하며 장애 감지 기준을 확인하고 있어요."}
          </p>
          {catchingUp && <p className="mt-1">확인된 결과를 단계별로 보여주고 있어요.</p>}
          {(activeStep?.event === "detected" || (running && !trial.incident_id)) && <p className="mt-1">
            {trial.required_windows}개 관측 구간 중 {trial.observed_windows}개를 확인했어요.
            {latest?.signal && " 최근에 확인한 문제는 " + label(latest.signal, providerSignals) + "입니다."}
          </p>}
          {activeStep?.event === "validated" && <p className="mt-1">
            {trial.validation_windows}개 재검증 구간 중 {validationCount}개를 확인했어요.
          </p>}
          {(activeStep?.event === "applied" || activeStep?.event === "validated") && order && <p className="mt-1">선택한 복구 방법은 {order}입니다.</p>}
          {activeStep && (running || recordedSteps[shownCount + 1]) && <p className="mt-2 font-medium">
            {recordedSteps[shownCount + 1] ? "다음 기록은 ‘" + recordedSteps[shownCount + 1].title + "’이에요." : "다음 단계는 서버 기록이 확인되면 표시해요."}
          </p>}
          {!activeStep && trial.release_reason && <>
            <p className="mt-1">마지막 완료 단계는 {recordedSteps[shownCount - 1]?.title ?? "감지 전"}입니다.</p>
            {incident?.final_mode && <p className="mt-1 font-medium">{cacheRecovery
              ? "저장된 혼잡 정보로 응답을 유지했어요. 장애 주입 중 원래 API의 연결 실패는 이력에 남아 있어요."
              : "최종 결과는 " + label(incident.final_mode, outcomes) + "입니다."}</p>}
          </>}
        </div>}
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section aria-label="복구 전략 선택 현황" className={panelClass}>
          <h2 className="text-lg font-bold">복구 전략 선택 현황</h2>
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {strategies.map(strategy => (
              <li key={strategy.title} data-selected={!!strategy.action && strategy.action === plan?.action}
                className={dashboardStyles.trialStrategy}>{strategy.title}
                <span>{strategy.action && strategy.action === plan?.action ? "선택" : "—"}</span></li>
            ))}
          </ul>
          {plan?.reasons.length ? <p className="text-sm"><strong>선택 근거</strong> {plan.reasons.join(" ")}</p>
            : <p className="text-sm text-slate-600">전략 선택이 기록되면 근거가 표시됩니다.</p>}
        </section>
        <section aria-label="실시간 이벤트 로그" className={panelClass}>
          <h2 className="text-lg font-bold">실시간 이벤트 로그</h2>
          <ol className="max-h-52 divide-y overflow-auto text-sm">
            {events.map((event, index) => <li key={event.at + index} className="flex gap-3 py-2">
              <time dateTime={event.at} className="shrink-0 text-slate-600">{displayTime(event.at)}</time>
              <span>{label(event.note, trialEventLabels)}</span>
            </li>)}
          </ol>
          {!events.length && <p className="text-sm text-slate-600">저장된 사건 이벤트가 없습니다.</p>}
        </section>
      </div>

      {!!series.length && <section aria-label="복구 결과" className={panelClass}>
        <h2 className="text-lg font-bold">복구 결과</h2>
        <dl className="grid grid-cols-2 gap-3 text-sm lg:grid-cols-4">
          <div><dt>p95 응답 시간</dt><dd className="font-bold">{formatLatency(before?.p95_ms)} → {formatLatency(after?.p95_ms)}</dd></div>
          <div><dt>유효 응답률</dt><dd className="font-bold">{formatRate(before?.valid_rate)} → {formatRate(after?.valid_rate)}</dd></div>
          <div><dt>{trial?.scenario === "A2" || trial?.scenario === "C" ? "경로 공급원 최대 동시 처리 수" : "모의 공급원 호출 수"}</dt>
            <dd className="font-bold">{(trial?.scenario === "A2" || trial?.scenario === "C" ? before?.peak : before?.provider_calls) ?? "—"} → {(trial?.scenario === "A2" || trial?.scenario === "C" ? after?.peak : after?.provider_calls) ?? "—"}</dd></div>
          <div><dt>최종 복구 상태</dt><dd className="font-bold">{label(incident?.final_mode, outcomes)}</dd></div>
        </dl>
        <div className="grid gap-4 lg:grid-cols-2">
          <div>
            <h3 className="text-sm font-bold">구간별 p95 응답 시간</h3>
            <TrialLatencyChart series={series} thresholdMs={routeTrial ? trial?.threshold_ms : undefined} />
          </div>
          <div>
            <h3 className="text-sm font-bold">복구 처리 요약</h3>
            <p className="text-sm">{order ?? "선택한 전략 대기"} · {trial?.release_reason ? releaseLabels[trial.release_reason] : "주입 해제 전"}</p>
            {incident?.metrics_after?.action_counts && (
              <p className="text-sm">{formatActionCounts(incident.metrics_after.action_counts)}</p>
            )}
            {incident && <button type="button" className={secondaryButton} aria-expanded={showDetails}
              onClick={() => setShowDetails(!showDetails)}>{showDetails ? "상세 닫기" : "상세 기록 보기"}</button>}
          </div>
        </div>
        {showDetails && incident && <IncidentDetail incident={incident} />}
      </section>}
    </div>
  );
}

function TrialLatencyChart({ series, thresholdMs }: { series: TrialPoint[]; thresholdMs?: number }) {
  const visible = series.filter((point): point is TrialPoint & { p95_ms: number } => point.p95_ms != null);
  if (!visible.length) return <p className="text-sm text-slate-600">응답 시간 표본 대기 중</p>;
  const max = Math.max(...visible.map(point => point.p95_ms), thresholdMs ?? 0, 1);
  const points = visible.map((point, index) => ({
    ...point,
    x: 14 + index * 292 / Math.max(visible.length - 1, 1),
    y: 86 - point.p95_ms / max * 70,
  }));
  return (
    <svg className={dashboardStyles.trialChart} viewBox="0 0 320 100" role="img" aria-label="구간별 p95 응답 시간 변화">
      <path d="M 14 10 V 86 H 306" fill="none" stroke="var(--color-line-strong)" />
      {thresholdMs != null && <g>
        <line x1="14" x2="306" y1={86 - thresholdMs / max * 70} y2={86 - thresholdMs / max * 70}
          stroke="var(--color-crowd-orange)" strokeDasharray="5 3" />
        <text x="306" y={82 - thresholdMs / max * 70} textAnchor="end" fontSize="9" fill="var(--color-ink)">3초 감지 기준</text>
      </g>}
      <polyline points={points.map(point => point.x + "," + point.y).join(" ")} fill="none" stroke="var(--color-muted)" strokeWidth="2" />
      {points.map(point => <circle key={point.at} cx={point.x} cy={point.y} r="4"
        fill={point.phase === "after_action" ? "var(--color-crowd-green)" : "var(--color-brand)"}>
        <title>{displayTime(point.at)} · {formatLatency(point.p95_ms)}</title>
      </circle>)}
    </svg>
  );
}

function formatActionCounts(counts: ActionCounts) {
  const names: Record<keyof ActionCounts, string> = {
    retry_calls: "재시도", blocked_calls: "차단", half_open_probes: "탐색 호출", half_open_failures: "탐색 실패",
  };
  return (Object.keys(names) as (keyof ActionCounts)[])
    .filter(key => counts[key] != null)
    .map(key => names[key] + " " + counts[key] + "건")
    .join(" · ");
}

function formatRate(value?: number) {
  return value == null ? "—" : (value * 100).toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + "%";
}

function formatLatency(value?: number | null) {
  return value == null ? "—" : value.toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + " ms";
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
  const failureCounts = Object.entries(incident.detection?.failures ?? {});
  const hypotheses = (incident.diagnosis?.hypotheses ?? []).filter((item): item is string => typeof item === "string");
  return (
    <section aria-label="사건 상세" className="space-y-3">
      <h3 className="font-bold">{label(incident.failure_domain, domains)} · {label(incident.status, states)}{incident.test_mode && " · 시험 사건"}</h3>
      <p className="break-all text-sm">사건 ID {incident.incident_id}</p>
      {incident.final_mode && <p className="text-sm font-semibold">최종 결과 {label(incident.final_mode, outcomes)}</p>}
      <h4 className="text-sm font-bold">감지 근거</h4>
      {incident.metrics_before.early_warning?.lead_seconds != null && (
        <p className="text-sm font-semibold text-amber-800">
          장애 감지 {incident.metrics_before.early_warning.lead_seconds}초 전 조짐 발견
          {" · "}{displayTime(incident.metrics_before.early_warning.at)}
        </p>
      )}
      <p className="text-sm">{incident.detection_rule}</p>
      {failureCounts.length > 0 ? (
        <p className="text-sm">{failureCounts.map(([kind, count]) => label(kind, providerSignals) + " " + count + "건").join(" · ")}
          {incident.detection?.route_p95_ms != null && " · 귀가 경로 p95 " + formatLatency(incident.detection.route_p95_ms)}</p>
      ) : incident.detection && (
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
      {incident.metrics_after?.action_counts && <p className="text-sm">{formatActionCounts(incident.metrics_after.action_counts)}</p>}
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
