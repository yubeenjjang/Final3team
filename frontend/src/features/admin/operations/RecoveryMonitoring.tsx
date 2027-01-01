"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Activity, BarChart3, Check, ClipboardList, Clock3, Layers, Play, RotateCcw, Settings2, Target, Zap } from "lucide-react";
import { apiPost } from "@/lib/api/client";
import { RouteRecoveryComparison, type RouteRecoveryComparisonData } from "./RouteRecoveryComparison";
import { ServiceMonitoringCharts, type MonitoringEvent, type MonitoringPoint, type TrafficBucket, type TrafficCount } from "./ServiceMonitoringCharts";
import {
  Pagination, ResourceView, buttonClass, displayTime, errorMessage, inputClass, panelClass, secondaryButton, useAdminResource,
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
  recovery_started_at?: string | null;
  closed_at: string | null; test_mode: boolean; final_mode: string | null; mttr_s: number | null;
};
type Metrics = {
  to: string;
  summary: { p95_ms: number | null; offered_requests: number | null; valid_route_rate: number | null };
  detection_p95_ms?: number | null;
  series: { window_at: string; offered_requests: number; mean_ms?: number | null; p95_ms: number | null; db_p95_ms?: number | null; upstream_p95_ms?: number | null;
    valid_route_rate: number | null; error_rate: number | null; is_mock: boolean }[];
};
type IncidentDetails = Omit<Incident, "mttr_s"> & {
  metrics_baseline?: { festival_demo?: string | null } | null;
  metrics_before: Metrics["summary"] & { early_warning?: EarlyWarning };
  metrics_after: (Metrics["summary"] & { action_counts?: ActionCounts }) | null;
  route_recovery_comparison?: RouteRecoveryComparisonData | null;
  detection: { p95_ms?: number | null; sample_count?: number; threshold_exceeded_for_s?: number; evidence_refs?: string[];
    failures?: Record<string, number>; route_p95_ms?: number | null } | null;
  diagnosis: { agent_run_id?: string | null; hypotheses?: unknown[]; evidence_refs?: string[] } | null;
  recovery_plans: {
    plan_id: string; action: string | null; policy_verdict: string; agent_run_id: string | null;
    reasons: string[]; attempt_id?: string | null;
  }[];
  recovery_attempts: {
    attempt_id: string; action: string; validation_result: string; validated_at: string | null;
    rollback_reason: string | null;
    after_metrics?: { p95_ms?: number | null; valid_route_rate?: number } | null;
  }[];
  status_history: { from: string | null; to: string; at: string; note: string | null; ref_id?: string | null }[];
  agent_runs: { agent_run_id: string; agent_name: string; status: string; model?: string | null }[];
};
type IncidentPage = { items: Incident[]; total: number; page_size: number };
const refreshMs = 10000;
const dashboardPanel = "min-w-0 space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm";
const compactButton = "inline-flex min-h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50";
const eventClock = new Intl.DateTimeFormat("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZone: "Asia/Seoul" });

function label(value: string | null | undefined, names: Record<string, string>) {
  return value ? names[value] ?? value : "—";
}

export function RecoveryMonitoring() {
  return (
    <div className="space-y-3">
      <LocalRecoveryTrialCard />
      <IncidentList live />
    </div>
  );
}

function LiveMonitoring({ controls }: { controls?: ReactNode }) {
  const metrics = useAdminResource<Metrics>("/admin/route-metrics", { phase: "live", window: "10s" }, refreshMs);
  const incidents = useAdminResource<IncidentPage>("/admin/incidents", { test_mode: false, page_size: 50 }, refreshMs);
  const [lastMetrics, setLastMetrics] = useState<Metrics>();
  const [lastIncidents, setLastIncidents] = useState<IncidentPage>();
  const next = metrics.result?.data;
  const nextIncidents = incidents.result?.data;
  useEffect(() => { if (next) setLastMetrics(next); }, [next]);
  useEffect(() => { if (nextIncidents) setLastIncidents(nextIncidents); }, [nextIncidents]);
  const data = next ?? lastMetrics;
  const active = (nextIncidents ?? lastIncidents)?.items.filter(incident => incident.status !== "closed");
  const markers: MonitoringEvent[] = (nextIncidents ?? lastIncidents)?.items
    .filter(incident => incident.failure_domain === "internal_route" || incident.failure_domain === "route_upstream")
    .flatMap(incident => [
      { at: incident.detected_at, label: "장애 감지", stage: "fault" as const },
      ...(incident.recovery_started_at ? [{ at: incident.recovery_started_at, label: "복구 시작", stage: "recovery" as const }] : []),
      ...(incident.closed_at ? [{ at: incident.closed_at, label: incident.final_mode === "normal_recovered" ? "정상화 확인" : "사건 종료",
        stage: incident.final_mode === "normal_recovered" ? "restored" as const : "ended" as const }] : []),
    ]) ?? [];
  return <ServiceMonitoringCharts title="운영 지표 · 귀가 경로" windowSeconds={10} followClock initialRange={900}
    activeCount={active?.length} activeLabel={active?.length === 0 ? "진행 중 운영 사건 없음" : undefined}
    controls={<>{controls}<button type="button" className={compactButton} onClick={() => { metrics.reload(); incidents.reload(); }} aria-label="운영 지표 새로고침"><RotateCcw size={14} /></button></>}

    to={data?.to ?? new Date().toISOString()} threshold={data?.detection_p95_ms}
    notice={metrics.result?.error ?? (data ? data.series.some(point => !point.is_mock) ? "10초 집계 · 완료된 관측 구간 기준" : "최근 15분 동안 저장된 경로 지표가 없습니다." : "운영 지표를 조회하고 있습니다.")}
    events={markers} points={(data?.series ?? []).filter(point => !point.is_mock).map(point => ({
      at: new Date(Date.parse(point.window_at) + 10000).toISOString(), rps: point.offered_requests / 10,
      mean: point.mean_ms ?? null, p95: point.p95_ms, dbP95: point.db_p95_ms,
      providers: point.upstream_p95_ms == null ? [] : [{ name: "경로 공급원 p95", latency_ms: point.upstream_p95_ms, valid: true }],
      success: point.valid_route_rate == null ? null : point.valid_route_rate * 100,
      error: point.error_rate == null ? null : point.error_rate * 100,
    }))} />;
}


type ActionCounts = Partial<Record<"retry_calls" | "blocked_calls" | "half_open_probes" | "half_open_failures", number>>;
type EarlyWarning = { at: string; from_p95_ms?: number; p95_ms?: number; signal?: string; lead_seconds?: number };
type TrialPoint = { at: string; phase: "baseline" | "fault" | "after_action"; p95_ms: number | null; db_p95_ms?: number | null;
  offered_requests?: number; window_seconds?: number; error_rate?: number; mean_ms?: number | null;
  providers?: MonitoringPoint["providers"];
  valid_rate: number; provider_calls: number; peak: number; signal?: string | null; action_counts?: ActionCounts };
type TrialState = {
  available: boolean;
  model_available: boolean;
  mode?: "worker";
  allowed_scenarios?: string[];
  supported_scenarios?: (keyof typeof demoTypes)[];
  traffic_active?: boolean;
  traffic_failed?: boolean;
  normal_points?: MonitoringPoint[];
  trial_points?: MonitoringPoint[];
  trial: {
    trial_id: string;
    status: "running" | "completed" | "failed" | "stopped" | "expired";
    scenario: keyof typeof faultTypes;
    judge_mode: "rules" | "model";
    incident_id: string | null;
    incident_detail?: IncidentDetails;
    observed_windows: number;
    required_windows: number;
    validation_windows: number;
    threshold_ms: number;
    db_threshold_ms?: number | null;
    latency_events?: { at: string; note: string }[];
    latency_diagnosis?: string | null;
    latency_strategy?: string | null;
    latency_verified?: boolean;
    early_warning?: EarlyWarning | null;
    warning_only?: boolean;
    skip_warning?: boolean;
    warning_cleared?: boolean;
    recovery_hold?: string | null;
    injected_at?: string | null;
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

const demoTypes = {
  A1: "A-1. 동일 요청 폭주",
  DEMO_A1: "A-2-1. 여러 목적지 귀가 요청 폭주 · 높음",
  DEMO_A2: "A-2-2. 여러 목적지 귀가 요청 폭주 · 매우 높음",
  DEMO_B1: "B-1. 주 길찾기 API 장애 · 대체 API 전환",
  DEMO_B2: "B-2. 혼잡 정보 API 일부 장애",
  DEMO_C1: "C-1. 귀가 요청 폭주 + 주 길찾기 API 장애",
  DEMO_C2: "C-2. 귀가 요청 폭주 + 혼잡 정보 API 일부 장애",
  DEMO_D1: "D-1. 사용자 응답 지연",
  DEMO_F1: "F-1. DB 응답 지연",
} as const;
const demoPreviews = {
  DEMO_A1: "동시 처리 제한 후 같은 부하에서 경로 응답이 회복되는지 확인해요.",
  DEMO_A2: "첫 조치로 부족하면 대기열 상한을 적용하고 제한 운영을 검증해요.",
  DEMO_B1: "격리된 주 길찾기 API 장애가 지속되는 동안 대체 공급원의 유효 경로를 확인해요.",
  DEMO_B2: "실패한 정보원 하나를 제외하고 남은 두 정보의 응답을 확인해요.",
  DEMO_C1: "귀가 요청 폭주 속에서 처리량을 제한하고 대체 길찾기 API로 전환해요.",
  DEMO_C2: "귀가 요청 폭주 속에서 처리량을 제한하고 사용 가능한 혼잡 정보만 확인해요.",
  DEMO_D1: "격리 챗봇 요청의 처리 대기 지연을 관측하고 대체 워커를 검증해요.",
  DEMO_F1: "격리 회원 취향 조회를 지연시켜 최근 취향 캐시와 직접 조회를 검증해요.",
} as const;

const faultTypes = {
  ...demoTypes,
  A2: "A-2. 서로 다른 경로 요청 폭주",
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
  { title: "대체 API 전환", action: "fallback_provider_switch" },
];
const releaseLabels = {
  manual: "강제 중단으로 해제", automatic: "제한 시간 만료로 자동 해제",
  completed: "시험 완료로 해제", failed: "실행 오류로 해제",
};
const trialEventLabels: Record<string, string> = {
  ...eventLabels, reserved: "복구 전략 선택 및 예약",
};

const trafficBucketSeconds = 10;

function countRecentRequests(points: MonitoringPoint[]): TrafficCount[] {
  const requests = new Map(points.map(point => [Date.parse(point.at), point.rps]));

  return points.flatMap(point => {
    if (point.rps == null) return [];
    const at = Date.parse(point.at);
    const recent = [0, 1, 2, 3, 4].map(seconds => requests.get(at - seconds * 1000));
    return [{
      at: point.at,
      count: point.rps,
      fiveSecondCount: recent.every(value => value != null)
        ? recent.reduce<number>((total, value) => total + (value ?? 0), 0)
        : null,
    }];
  });
}

function completedTrafficBuckets(
  normal: MonitoringPoint[], series: TrialPoint[], now: number, trialStart?: string | null, trialEnd?: string | null, bucketSeconds = trafficBucketSeconds,
): TrafficBucket[] {
  const interval = bucketSeconds * 1000;
  const from = trialStart ? Date.parse(trialStart) : Infinity;
  const to = trialEnd ? Date.parse(trialEnd) : Infinity;
  const counts = new Map<number, number>();

  for (const point of normal) {
    const end = Math.ceil(Date.parse(point.at) / interval) * interval;
    if (point.rps == null || end > now || (end > from && end - interval < to)) continue;
    counts.set(end, (counts.get(end) ?? 0) + point.rps);
  }
  for (const point of series) {
    if (point.offered_requests == null || (point.window_seconds ?? bucketSeconds) !== bucketSeconds) continue;
    const end = Date.parse(point.at) + interval;
    if (end <= now && (point.phase !== "baseline" || !counts.has(end))) counts.set(end, point.offered_requests);
  }

  return [...counts].sort(([a], [b]) => a - b).map(([at, count]) => ({ at: new Date(at).toISOString(), count }));
}

function LocalRecoveryTrialCard() {
  const trialResource = useAdminResource<TrialState>(trialPath, undefined, 500);
  const [scenario, setScenario] = useState<keyof typeof faultTypes | "">("");
  const [startedTrial, setStartedTrial] = useState<TrialState["trial"]>(null);
  const [hiddenTrialId, setHiddenTrialId] = useState<string>();
  const trialData = trialResource.result?.data;
  const [retainedTrialData, setRetainedTrialData] = useState<TrialState>();
  useEffect(() => { if (trialData) setRetainedTrialData(trialData); }, [trialData]);
  const monitoring = trialData ?? retainedTrialData;
  const liveWorkerTrial = monitoring?.allowed_scenarios?.length === 1
    && monitoring.allowed_scenarios[0] === "DEMO_F1";
  const isolatedWorkerTrial = monitoring?.mode === "worker" && !liveWorkerTrial;
  const workerTrial = liveWorkerTrial || isolatedWorkerTrial;
  const allowedScenarios = monitoring?.allowed_scenarios
    ?? (isolatedWorkerTrial ? monitoring?.supported_scenarios ?? [] : Object.keys(demoTypes));
  const scenarioAvailable = allowedScenarios.includes(scenario);
  const canStart = trialData?.available === true && scenarioAvailable;
  const latestTrial = monitoring?.trial;
  const trial = startedTrial && latestTrial?.trial_id !== startedTrial.trial_id
    ? startedTrial
    : latestTrial?.trial_id !== hiddenTrialId ? latestTrial : undefined;
  const displayedScenario = trial?.scenario ?? scenario;
  const detail = useAdminResource<IncidentDetails>(
    !isolatedWorkerTrial && trial?.incident_id ? "/admin/incidents/" + encodeURIComponent(trial.incident_id) : null,
    undefined, 1200,
  );
  const incident = isolatedWorkerTrial ? trial?.incident_detail
    : detail.result?.data?.incident_id === trial?.incident_id ? detail.result?.data : undefined;
  const [duration, setDuration] = useState(180);
  const [flow, setFlow] = useState<keyof typeof trialFlows>("full");
  const [busy, setBusy] = useState(false);
  const [showDetails, setShowDetails] = useState(false);
  const [error, setError] = useState("");
  const trafficActive = monitoring?.traffic_active ?? false;
  const [selectedView, setMonitorView] = useState<"live" | "trial">();
  const showTrialMonitoring = Boolean(monitoring?.available || trial?.status === "running");
  const monitorView = showTrialMonitoring ? selectedView ?? "trial" : "live";
  const [trafficBusy, setTrafficBusy] = useState(false);
  async function toggleTraffic() {
    setTrafficBusy(true);
    setError("");
    try {
      await apiPost(trialPath + "/traffic/" + (trafficActive ? "stop" : "start"), {});
      trialResource.reload();
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setTrafficBusy(false);
    }
  }
  const running = trial?.status === "running";
  const events = incident?.status_history ?? trial?.latency_events ?? [];
  const recordedSteps = events.flatMap(event => {
    const step = trialSteps.find(item => item.event === event.note);
    return step ? [step] : [];
  }).filter((step, index, steps) => steps.findIndex(item => item.event === step.event) === index);
  const compoundCrowdTrial = trial?.scenario === "DEMO_C2" || trial?.scenario === "C";
  const databaseTrial = trial?.scenario === "DEMO_F1";
  const latencyTrial = databaseTrial || trial?.scenario === "DEMO_D1";
  const routeTrial = ["A1", "A2", "DEMO_A1", "DEMO_A2", "C", "DEMO_C1", "DEMO_C2"].some(item => item === displayedScenario);
  const warningOnlyRequested = flow === "warning";
  const warningOnlyTrial = trial?.warning_only ?? warningOnlyRequested;
  const activeStep = running ? recordedSteps.at(-1) : undefined;
  const plan = incident?.recovery_plans.filter(plan => plan.action && plan.policy_verdict === "allowed").at(-1);
  const cacheRecovery = incident?.final_mode === "valid_cache";
  const diagnosisSummary = trial?.latency_diagnosis ?? incident?.diagnosis?.hypotheses?.find((value): value is string => typeof value === "string");
  const series = trial?.series ?? [];
  const useRules = scenario === "A1" || scenario.startsWith("DEMO_") || warningOnlyRequested;
  const modelUnavailable = Boolean(scenario && !useRules && !trialResource.result?.data?.model_available);
  const warning = trial?.early_warning;
  const recordedWarning = incident?.metrics_before.early_warning ?? warning;
  const waitingForInjection = running && (!trial.injected_at || Date.parse(trial.injected_at) > Date.now());
  const observing = Boolean(running && !waitingForInjection && !trial?.release_reason && !recordedSteps.length && !trial?.incident_id && !trial?.warning_cleared);
  const latest = series.at(-1);
  const threshold = routeTrial || latencyTrial ? trial?.threshold_ms : undefined;
  const detectionThreshold = databaseTrial ? trial?.db_threshold_ms : threshold;
  const detectionValue = databaseTrial ? latest?.db_p95_ms : latest?.p95_ms;
  const thresholdExceeded = !warningOnlyTrial && detectionValue != null && detectionThreshold != null && detectionValue > detectionThreshold;
  const warningActive = observing && !trial?.skip_warning && !thresholdExceeded;
  const detectingFault = observing && (trial?.skip_warning || thresholdExceeded);
  // The current local trial measures two windows before evaluating the warning.
  const warningWindows = 2;
  const observedWarningWindows = Math.min(trial?.observed_windows ?? 0, warningWindows);
  const before = series.filter(point => point.phase === "fault").at(-1);
  const after = series.filter(point => point.phase === "after_action").at(-1);
  const validationCount = series.filter(point => point.phase === "after_action").length;
  const validationResult = incident?.recovery_attempts.filter(attempt => attempt.validated_at).at(-1)?.validation_result;
  const order = trial?.latency_strategy ?? (plan?.action ? strategies.find(strategy => strategy.action === plan.action)?.title ?? label(plan.action, actions) : undefined);
  const baseline = series.filter(point => point.phase === "baseline").at(-1);
  const applied = events.filter(event => event.note === "applied").at(-1);
  const trialStart = series[0]?.at ?? trial?.injected_at;
  const completedAt = incident?.closed_at ?? trial?.released_at;
  const latencyChange = before?.p95_ms != null && before.p95_ms > 0 && after?.p95_ms != null
    ? ((after.p95_ms - before.p95_ms) / before.p95_ms) * 100
    : null;
  const rateChange = before && after ? (after.valid_rate - before.valid_rate) * 100 : null;
  const unsuccessfulTrial = trial?.status === "failed" || trial?.status === "stopped" || trial?.status === "expired"
    || trial?.release_reason === "failed" || trial?.release_reason === "manual" || trial?.release_reason === "automatic";
  const resultLabel = unsuccessfulTrial
    ? trial?.release_reason && trial.release_reason !== "completed"
      ? releaseLabels[trial.release_reason]
      : trial?.status === "stopped" ? "시험 중단"
      : trial?.status === "expired" ? "시간 만료 · 장애 해제 확인 대기"
      : "시험 실패"
    : trial?.warning_cleared ? "조짐 후 정상화"
    : trial?.latency_verified ? "정상 운영"
    : incident?.final_mode === "normal_recovered" ? "장애 후 정상화"
    : incident?.final_mode ? label(incident.final_mode, outcomes)
    : trial?.release_reason ? releaseLabels[trial.release_reason]
    : trial?.status === "expired" ? "시간 만료 · 장애 해제 확인 대기"
    : "결과 대기 중";
  const restored = !unsuccessfulTrial && (incident?.final_mode === "normal_recovered"
    || Boolean(trial?.warning_cleared || trial?.latency_verified));
  const detectedAt = incident?.detected_at ?? trial?.latency_events?.find(event => event.note === "detected")?.at;
  const completedSeconds = completedAt && detectedAt
    ? Math.max(0, Math.round((Date.parse(completedAt) - Date.parse(detectedAt)) / 1000))
    : null;
  const chartEvents: MonitoringEvent[] = [];
  if (trial?.injected_at) chartEvents.push({
    at: trial.injected_at, label: "장애 주입", stage: trial.skip_warning ? "injected" : "warning",
  });
  if (trial?.injected_at && detectionThreshold != null && !warningOnlyTrial) {
    const phaseEnd = detectedAt ?? completedAt;
    const nextStageAt = phaseEnd ? Date.parse(phaseEnd) : Infinity;
    const injectedAt = Date.parse(trial.injected_at);
    let exceeded = false;
    for (const point of series) {
      const at = Date.parse(point.at) + (point.window_seconds ?? trafficBucketSeconds) * 1000;
      const value = databaseTrial ? point.db_p95_ms : point.p95_ms;
      if (point.phase !== "fault" || at <= injectedAt || at >= nextStageAt || value == null) continue;
      const over = value > detectionThreshold;
      if (over === exceeded) continue;
      const stage = over ? "threshold" : trial.skip_warning ? "injected" : "warning";
      chartEvents.push({ at: new Date(at).toISOString(), label: over ? "임계값 초과" : "임계값 이하", stage });
      exceeded = over;
    }
  }
  if (detectedAt) chartEvents.push({ at: detectedAt, label: "장애 감지", stage: "fault" });
  const applications = events.filter(event => event.note === "applied");
  let waitingForValidation = false;
  for (const [index, application] of applications.entries()) {
    const nextApplication = applications[index + 1];
    const applicationAt = Date.parse(application.at);
    const phaseEnd = nextApplication?.at ?? completedAt;
    const phaseEndAt = phaseEnd ? Date.parse(phaseEnd) : Infinity;
    const validation = series.find(point => point.phase === "after_action" &&
      Date.parse(point.at) >= applicationAt && Date.parse(point.at) < phaseEndAt);
    if (!validation || Date.parse(validation.at) > applicationAt) {
      chartEvents.push({ at: application.at, label: "재검증 대기", stage: "validation_wait" });
    }
    if (validation) chartEvents.push({ at: validation.at, label: "복구 재검증", stage: "recovery" });
    else if (!phaseEnd && running) waitingForValidation = true;
  }
  const userLatencyEvents: MonitoringEvent[] | undefined = compoundCrowdTrial ? [] : undefined;
  if (userLatencyEvents && threshold != null) {
    const detectedTime = detectedAt ? Date.parse(detectedAt) : Infinity;
    let over = false;
    for (const point of series) {
      if (point.p95_ms == null) continue;
      const at = Date.parse(point.at) + (point.window_seconds ?? trafficBucketSeconds) * 1000;
      const exceeds = point.phase !== "baseline" && point.p95_ms > threshold;
      if (exceeds === over) continue;
      userLatencyEvents.push({
        at: new Date(at).toISOString(),
        label: exceeds ? "임계값 초과" : "임계값 이하",
        stage: exceeds ? "threshold" : "normal",
      });
      over = exceeds;
    }
    const eventsAtDetection = userLatencyEvents.filter(event => Date.parse(event.at) <= detectedTime);
    if (detectedAt && eventsAtDetection.at(-1)?.stage === "threshold") {
      userLatencyEvents.push({ at: detectedAt, label: "장애 감지", stage: "fault" });
    }
  }
  const normalPoints = monitoring?.normal_points ?? [];
  const currentTime = Date.now();
  const completedWindowEnd = series.reduce((latestEnd, point) => {
    const end = Date.parse(point.at) + (point.window_seconds ?? trafficBucketSeconds) * 1000;
    return end <= currentTime ? Math.max(latestEnd, end) : latestEnd;
  }, -Infinity);
  const observedTrialPoints = trial && trial.trial_id === latestTrial?.trial_id ? monitoring?.trial_points ?? [] : [];
  const previewPoints = running ? observedTrialPoints.filter(point => Date.parse(point.at) > completedWindowEnd) : [];
  const observeLocalDatabase = Boolean(trial && !latencyTrial);
  const firstPreviewTime = previewPoints[0]?.at;
  const previewHasObservations = previewPoints.some(point =>
    point.p95 != null || point.dbP95 != null || Boolean(point.providers?.length));
  const previewRequestCount = previewPoints.reduce((total, point) => total + (point.rps ?? 0), 0);
  const previewTraffic = firstPreviewTime && previewRequestCount > 0 ? {
    at: new Date(Math.max(completedWindowEnd, Date.parse(firstPreviewTime) - 1000)).toISOString(),
    count: previewRequestCount,
  } : undefined;
  const trafficStart = trial?.injected_at ?? trialStart;
  if (completedAt) {
    const stage = !restored ? "ended" : trial?.latency_verified ? "normal"
      : trial?.warning_cleared ? "warning_cleared" : "restored";
    chartEvents.push({ at: completedAt, label: resultLabel, stage });
    const closedAt = Date.parse(completedAt);
    const resumed = normalPoints.find(point => Date.parse(point.at) - 1000 >= closedAt &&
      point.rps != null && point.rps > 0 && point.success === 100 && point.p95 != null && point.p95 <= (threshold ?? 3000));
    if (resumed && !latencyTrial) chartEvents.push({ at: resumed.at, label: "정상 운영", stage: "normal" });
  }
  // Route baseline measurements and the latency fixture measure different request paths.
  const chartPoints: MonitoringPoint[] = latencyTrial ? [] : normalPoints
    .filter(point => !trafficStart || Date.parse(point.at) <= Date.parse(trafficStart) ||
      (completedAt != null && Date.parse(point.at) > Date.parse(completedAt)))
    .map(point => ({ ...point, intervalSeconds: 1 }));
  const useTrafficBuckets = routeTrial || Boolean(trial);
  const trafficCounts = useTrafficBuckets ? undefined : countRecentRequests(normalPoints);
  const latencyBucketSeconds = series[0]?.window_seconds ?? 4;
  const trafficBuckets = latencyTrial
    ? completedTrafficBuckets([], series, currentTime, trialStart, completedAt, latencyBucketSeconds)
    : useTrafficBuckets ? completedTrafficBuckets(normalPoints, series, currentTime, trafficStart ?? previewTraffic?.at, completedAt) : undefined;
  for (const point of series) {
    const seconds = point.window_seconds ?? 10;
    chartPoints.push({
      at: new Date(Date.parse(point.at) + seconds * 1000).toISOString(),
      intervalSeconds: seconds,
      rps: point.offered_requests == null ? null : point.offered_requests / seconds,
      mean: point.mean_ms ?? null, p95: point.p95_ms, dbP95: point.db_p95_ms, providers: point.providers, success: point.valid_rate * 100,
      error: point.error_rate == null ? null : point.error_rate * 100,
      freshness: point.signal === "stale" ? "오래된 관측 감지" : undefined,
    });
  }
  const followTrialClock = running || (!latencyTrial && trafficActive);
  const trialEnd = completedAt && !followTrialClock
    ? new Date(Math.min(currentTime, Date.parse(completedAt) + (latencyTrial ? 0 : 12000))).toISOString()
    : new Date().toISOString();
  const switchView = showTrialMonitoring && <div className="inline-flex items-center rounded-lg border border-slate-200 bg-white p-0.5" aria-label="모니터링 데이터 선택">
    {([{ mode: "live", name: "운영" }, { mode: "trial", name: workerTrial ? "AWS 워커 시험" : "격리 시험" }] as const).map(({ mode, name }) =>
      <button key={mode} type="button" aria-pressed={monitorView === mode} onClick={() => setMonitorView(mode)}
        className="rounded-md px-2.5 py-1 text-xs font-bold text-slate-600 aria-pressed:bg-slate-800 aria-pressed:text-white">{name}</button>)}
  </div>;
  const latestReservation = events.filter(event => event.note === "reserved").at(-1);
  const warningObserved = Boolean(recordedWarning || trial?.warning_cleared);
  const warningNotRecordedOnCompletion = databaseTrial && !warningOnlyTrial
    && trial?.status === "completed" && !unsuccessfulTrial && !warningObserved
    && (trial.latency_verified === true || incident?.final_mode === "normal_recovered");
  const flowSteps = warningOnlyTrial ? [
    { title: "조짐 관측", owner: "Monitor", done: warningObserved, active: warningActive && !warningObserved, description: "지표 이상 관측" },
    { title: "조짐 해제", owner: "Monitor", done: Boolean(trial?.warning_cleared), active: warningActive && warningObserved, description: "정상 응답 확인" },
    { title: "시험 완료", owner: "Backend", done: trial?.status === "completed", active: false, description: undefined },
  ] : [
    { title: "장애 조짐", owner: "Monitor", done: warningObserved || warningNotRecordedOnCompletion, active: warningActive,
      description: warningNotRecordedOnCompletion ? "별도 조짐 기록 없음"
        : recordedWarning?.lead_seconds != null ? `감지 ${recordedWarning.lead_seconds}초 전` : "지표 이상 관측" },
    ...trialSteps.map(step => ({
      title: step.title, owner: step.owner,
      done: recordedSteps.includes(step) && !(unsuccessfulTrial && step.event === "validated"),
      active: !warningActive && (step === activeStep || (detectingFault && step.event === "detected")),
      description: step.event === "reserved" && trial?.recovery_hold ? "선택 보류" : undefined,
    })),
  ];
  const flowProgress = warningOnlyTrial && completedAt ? resultLabel
    : `${flowSteps.filter(step => step.done).length} / ${flowSteps.length} 단계 ${warningNotRecordedOnCompletion ? "완료" : "기록"}`;
  const timeline = [
    ...(series[0] ? [{ at: series[0].at, text: "시험 관측 시작", tone: "bg-slate-400" }] : []),
    ...(trial?.injected_at ? [{ at: trial.injected_at, text: "장애 주입", tone: "bg-amber-500" }] : []),
    ...(recordedWarning ? [{ at: recordedWarning.at, text: "장애 조짐 감지", tone: "bg-amber-500" }] : []),
    ...events.map(event => ({
      at: event.at,
      text: event.note === "closed" ? resultLabel
        : event.note === "reserved" && order && event === latestReservation ? "복구 전략 선택 · " + order
        : unsuccessfulTrial && event.note === "validated" ? "재검증 기록 · 복구 효과 미확인"
        : label(event.note, trialEventLabels),
      tone: event.note === "detected" ? "bg-rose-600" : event.note === "diagnosis_recorded" ? "bg-violet-600"
        : event.note === "closed" && restored ? "bg-emerald-600" : "bg-blue-600",
    })),
    ...(!incident?.closed_at && trial?.released_at ? [{ at: trial.released_at, text: resultLabel, tone: restored ? "bg-emerald-600" : "bg-slate-500" }] : []),
  ].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));


  async function perform(action: "start" | "stop") {
    if (action === "start" && (!canStart || running || busy || modelUnavailable)) return;
    setBusy(true);
    setError("");
    try {
      if (action === "start") {
        setShowDetails(false);
        const started = await apiPost<TrialState>(trialPath, { scenario, duration_s: duration, judge_mode: useRules ? "rules" : "model", warning_only: warningOnlyRequested, skip_warning: flow === "sudden" });
        setStartedTrial(started.trial);
        setMonitorView("trial");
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
    <div className="space-y-3" aria-label="실시간 복구 현황">
      {monitorView === "live" ? <LiveMonitoring controls={switchView} /> : monitoring && <ServiceMonitoringCharts
        key={trial?.trial_id ?? "normal"}
        title={workerTrial ? "AWS 워커 시험 지표" : "격리 시험 지표 · 모의 공급원"}
        windowSeconds={latencyTrial ? latencyBucketSeconds : trafficBucketSeconds}
        followClock={followTrialClock}
        to={trialEnd}
        trialStart={trialStart ?? (latencyTrial ? previewTraffic?.at : undefined)}
        fitTrialRange={latencyTrial}
        showTrafficStages={!trial || routeTrial}
        latencyFaultMetric={databaseTrial ? "db" : latencyTrial ? "p95" : undefined}
        threshold={threshold}
        dbThreshold={trial?.db_threshold_ms}
        activeCount={trial?.incident_id && !incident?.closed_at && (running || incident) ? 1 : 0}
        activeLabel={running && !completedAt ? faultTypes[trial.scenario] : completedAt ? resultLabel : "진행 중 시험 사건 없음"}
        comparison={{
          rps: baseline?.offered_requests == null ? null : baseline.offered_requests / (baseline.window_seconds ?? 10),
          p95: after ? before?.p95_ms : null,
          success: after && before ? before.valid_rate * 100 : null,
        }}
        notice={trialResource.result?.error ?? (monitoring.traffic_failed ? "정상 시험 요청 수집에 실패했습니다." :
          completedAt ? resultLabel : waitingForValidation ? "재검증 대기 · 다음 관측값 확인 중"
            : waitingForInjection && previewHasObservations ? "정상 기준선 · 장애 주입 대기"
            : waitingForInjection ? "첫 정상 관측값 대기 중"
            : running ? "격리 시험 관측 중"
            : workerTrial ? "시험을 시작하면 실제 워커 관측값을 표시합니다."
            : trafficActive ? "정상 요청 관측 중 · 최대 15분" : "정상 시험 요청을 시작하면 기준선을 볼 수 있습니다.")}
        controls={<>{switchView}{!workerTrial && <button type="button" className={compactButton} disabled={trafficBusy}
          onClick={() => void toggleTraffic()}>{trafficActive ? "정상 시험 요청 중지" : "정상 시험 요청 시작"}</button>}
          <button type="button" className={compactButton} aria-label="시험 지표 새로고침"
            onClick={() => { trialResource.reload(); detail.reload(); }}><RotateCcw size={14} /></button></>}
        events={chartEvents}
        userLatencyEvents={userLatencyEvents}
        showCrowdProviderErrors={compoundCrowdTrial}
        databasePoints={observeLocalDatabase ? observedTrialPoints.filter(point => point.dbP95 != null) : undefined}
        collectingFirstSample={Boolean(running && !series.length)}
        points={chartPoints}
        previewPoints={previewPoints}
        trafficCounts={trafficCounts}
        trafficBuckets={trafficBuckets}
        pendingTraffic={previewTraffic}
      />}
      <section aria-label="장애 주입 제어" className={dashboardPanel}>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex items-center gap-2 text-base font-extrabold"><Settings2 size={18} className="text-slate-500" />장애 주입 제어</h2>
          <span className="rounded-full bg-slate-100 px-2 py-1 text-xs font-semibold text-slate-600">{workerTrial ? "AWS 워커 시험" : "격리 시험 환경"}</span>
        </div>
        <ResourceView {...trialResource}>{({ available }) => available || running ? (
          <div className="flex flex-wrap items-end gap-2.5">
            <label className="grid gap-1 text-sm font-semibold">장애 유형
              <select className={inputClass} disabled={busy || running} value={running ? displayedScenario : scenarioAvailable ? scenario : ""}
                onChange={event => {
                  setScenario(event.target.value as keyof typeof faultTypes | "");
                  setStartedTrial(null);
                }}>
                <option value="" disabled>장애 유형을 선택하세요</option>
                {Object.entries(demoTypes).map(([value, title]) => {
                  const supported = allowedScenarios.includes(value);
                  return <option key={value} value={value} disabled={!supported}>{title}{supported ? "" : " (연결 대기)"}</option>;
                })}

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
              <button type="button" className={buttonClass + " inline-flex items-center gap-2"} disabled={busy || running || !canStart || modelUnavailable}
                aria-describedby={modelUnavailable && !running ? "trial-model-unavailable" : undefined}
                onClick={() => void perform("start")}><Play size={15} fill="currentColor" aria-hidden="true" />장애 주입 시작</button>
              {modelUnavailable && !running && <p id="trial-model-unavailable" className="w-full text-sm text-amber-800">
                AI 모델 연결이 설정되지 않아 장애까지 진행할 수 없어요.
              </p>}
              {running && !trial.release_reason && <button type="button" className={secondaryButton} disabled={busy}
                onClick={() => void perform("stop")}>강제 중단</button>}
              {trial && !running && <button type="button" className={compactButton} disabled={busy}
                onClick={() => {
                  setHiddenTrialId(trial.trial_id);
                  setStartedTrial(null);
                  setScenario("");
                  setFlow("full");
                  setDuration(180);
                  setError("");
                  setShowDetails(false);
                  setMonitorView("trial");
                }}><RotateCcw size={14} />새 시험 준비</button>}
            </div>
          </div>
        ) : <p className="text-sm text-slate-600">{workerTrial ? "AWS 워커 시험 제어가 아직 활성화되지 않았습니다." : "로컬 시험이 비활성 상태입니다."}</p>}</ResourceView>
        {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
        {trial && <p role="status" className="text-sm text-slate-700">
          {faultTypes[trial.scenario]} · {trial.judge_mode === "model" ? "실제 모델" : "관측 규칙"} · {trial.incident_id ? "사건 ID " + trial.incident_id : trial.warning_only ? trialFlows.warning : trial.skip_warning ? trialFlows.sudden : trialFlows.full}
          {trial.expires_at && running && !trial.release_reason && " · 해제 예정 " + displayTime(trial.expires_at)}
          {trial.released_at && " · 해제 " + displayTime(trial.released_at)}
        </p>}
      </section>

      <section aria-label="실시간 Agent 협업 흐름" className={dashboardPanel}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-base font-extrabold"><Layers size={18} className="text-slate-500" />실시간 Agent 협업 흐름</h2>
          <span className="text-xs font-semibold text-slate-600">{flowProgress}</span>
        </div>
        <div className="grid items-center gap-3 xl:grid-cols-[minmax(0,3fr)_minmax(0,1fr)]">
          <ol aria-label={warningOnlyTrial ? "조짐 관측 및 정상화 단계" : "서버에 저장된 복구 단계"}
            className={"grid grid-cols-3 gap-y-3" + (warningOnlyTrial ? "" : " md:grid-cols-6")}>
            {flowSteps.map((step, index) => <li key={step.title} aria-current={step.active ? "step" : undefined}
              className="relative min-w-0 px-1 text-center">
              {index > 0 && <span aria-hidden="true" className={"absolute right-1/2 top-3.5 hidden h-0.5 w-full md:block " +
                (step.done || step.active ? "bg-emerald-400" : "bg-slate-200")} />}
              <span className={"relative mx-auto flex h-7 w-7 items-center justify-center rounded-full text-xs font-black " +
                (step.active ? "bg-blue-600 text-white ring-4 ring-blue-100" : step.done ? "bg-emerald-600 text-white" : "bg-slate-100 text-slate-500")}>
                {index === 0 && warningNotRecordedOnCompletion ? <span aria-label="별도 기록 없음">–</span>
                  : step.done && !step.active ? <Check size={16} aria-label="완료" /> : index + 1}
              </span>
              <strong className={"mt-2 block text-xs " + (step.active ? "text-blue-800" : "text-slate-900")}>{step.title}</strong>
              <span className="block text-xs text-slate-500">{step.owner}</span>
              {step.description && <span className="block text-[11px] text-slate-600">{step.description}</span>}
            </li>)}
          </ol>
          <div className="[&>div]:!p-3 [&>p]:!p-3">
        {!trial && !scenario && <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">장애 유형을 선택하고 장애 주입 시작을 눌러 주세요.</p>}
        {!trial && scenario && <div className="rounded-lg bg-slate-50 p-4 text-sm text-slate-700" role="status">
          <p className="font-semibold">시험 시작 전 · {faultTypes[scenario]}</p>
          <p className="mt-1">{{ ...scenarioPreviews, ...demoPreviews }[scenario]}</p>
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
          {trial.warning_cleared ? "시험 조건을 정상으로 돌린 뒤 장애 조짐이 해제됐어요. 정상 응답을 확인했습니다."
            : trial.release_reason === "completed" ? recordedWarning
              ? "관찰을 마쳤지만 조짐이 해제됐는지는 확인하지 못했어요."
              : "관찰 구간에서 조짐이 확인되지 않아 시험을 마쳤어요."
              : trial.release_reason ? trialEndDescriptions[trial.release_reason] : "장애 조짐이 나타나는지 관찰하고 있어요."}
        </p>}
        {trial && !trial.warning_only && !warningActive && <div className="rounded-xl bg-blue-50 p-4 text-xs leading-relaxed text-slate-700" role="status" aria-atomic="true">
          <p className="flex items-center gap-1.5 font-bold text-blue-950"><Target size={16} className="shrink-0 text-blue-600" />
            {completedAt ? resultLabel : waitingForValidation ? "재검증 대기" : waitingForInjection ? "장애 주입 대기"
              : activeStep ? activeStep.title : trial.incident_id ? "서버 기록 대기"
              : thresholdExceeded ? "임계값 초과 · 장애 확인 중" : "장애 감지 기준 확인 중"}
          </p>
          <p className="mt-1">
            {waitingForValidation ? "복구 조치를 적용했어요. 다음 관측 구간의 결과를 기다리고 있어요."
              : waitingForInjection ? "다음 관측 구간에 장애 요청을 시작해요."
              : activeStep?.event === "detected" ? "관측 결과가 장애 감지 기준을 충족해 서버가 사건을 기록했어요."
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
          {(activeStep?.event === "detected" || (running && !trial.incident_id)) && <p className="mt-1">
            {trial.required_windows}개 관측 구간 중 {trial.observed_windows}개를 확인했어요.
            {latest?.signal && " 최근에 확인한 문제는 " + label(latest.signal, providerSignals) + "입니다."}
          </p>}
          {activeStep?.event === "validated" && <p className="mt-1">
            {trial.validation_windows}개 재검증 구간 중 {validationCount}개를 확인했어요.
          </p>}
          {(activeStep?.event === "applied" || activeStep?.event === "validated") && order && <p className="mt-1">선택한 복구 방법은 {order}입니다.</p>}
          {!activeStep && trial.release_reason && <>
            <p className="mt-1">마지막 완료 단계는 {flowSteps.filter(step => step.done).at(-1)?.title ?? "감지 전"}입니다.</p>
            {incident?.final_mode && <p className="mt-1 font-medium">{cacheRecovery
              ? "저장된 혼잡 정보로 응답을 유지했어요. 장애 주입 중 원래 API의 연결 실패는 이력에 남아 있어요."
              : "최종 결과는 " + label(incident.final_mode, outcomes) + "입니다."}</p>}
          </>}
        </div>}
          </div>
        </div>
      </section>

      <div className="grid gap-3 lg:grid-cols-2">
        <section aria-label="원인 진단 및 복구 전략" className={dashboardPanel}>
          <h2 className="flex items-center gap-2 text-base font-extrabold"><Activity size={18} className="text-slate-500" />원인 진단 및 복구 전략</h2>
          <div className="grid h-fit gap-2.5 sm:grid-cols-2">
            <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
              <h3 className="flex items-center gap-2 text-sm font-extrabold"><ClipboardList size={16} className="text-slate-500" />진단 결과</h3>
              {incident?.diagnosis ? <ul className="space-y-1.5 text-xs leading-relaxed text-slate-700">
                {(incident.diagnosis.hypotheses ?? []).filter((item): item is string => typeof item === "string")
                  .map((item, index) => <li key={index} className="flex gap-1.5"><Check size={14} className="mt-0.5 shrink-0 text-slate-500" />{item}</li>)}
                {incident.detection?.route_p95_ms != null && <li className="flex gap-1.5"><Check size={14} className="mt-0.5 shrink-0 text-slate-500" />
                  감지 시 p95 {formatLatency(incident.detection.route_p95_ms)}</li>}
                {!diagnosisSummary && incident.detection?.route_p95_ms == null && <li>진단 기록이 저장됐습니다.</li>}
              </ul> : <p className="text-xs text-slate-600">{diagnosisSummary ?? (incident ? "원인을 분석하고 있습니다." : "장애가 감지되면 원인이 표시됩니다.")}</p>}
            </div>
            <div className="space-y-2 rounded-xl border border-emerald-100 bg-emerald-50 p-3">
              <h3 className="flex items-center gap-2 text-sm font-extrabold"><Zap size={16} className="text-emerald-700" />복구 전략</h3>
              <div className="flex flex-wrap items-center gap-2">
                <strong className="text-sm text-slate-900">{order ?? (trial?.recovery_hold ? "선택 보류" : "전략 선택 대기")}</strong>
                {applied && <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-bold text-emerald-800">조치 적용 기록</span>}
              </div>
              {plan?.reasons.length ? <p className="break-words text-xs leading-relaxed text-slate-700">{plan.reasons.join(" ")}</p> : null}
            </div>
          </div>
        </section>
        <section aria-label="실시간 이벤트 타임라인" className={dashboardPanel}>
          <h2 className="flex items-center gap-2 text-base font-extrabold"><Clock3 size={18} className="text-slate-500" />실시간 이벤트 타임라인</h2>
          <ol className="max-h-44 space-y-0.5 overflow-auto">
            {timeline.map((event, index) => <li key={event.at + index}
              className={"relative flex items-baseline gap-2 rounded-md py-1 pl-6 pr-2 text-xs " +
                (index === timeline.length - 1 ? "bg-blue-50 font-bold text-slate-900" : "text-slate-700")}>
              <span aria-hidden="true" className="absolute bottom-0 left-[11px] top-0 w-px bg-slate-200" />
              <span aria-hidden="true" className={"absolute left-2 top-1/2 h-2 w-2 -translate-y-1/2 rounded-full " + event.tone} />
              <time dateTime={event.at} className="shrink-0 tabular-nums text-slate-600">{eventClock.format(new Date(event.at))}</time>
              <span>{event.text}</span>
            </li>)}
          </ol>
          {!timeline.length && <p className="text-xs text-slate-600">시험을 시작하면 주요 이벤트가 여기에 표시됩니다.</p>}
        </section>
      </div>

      <section aria-label="복구 결과" className={dashboardPanel}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="flex items-center gap-2 text-base font-extrabold"><BarChart3 size={18} className="text-slate-500" />복구 결과</h2>
            <span className={"rounded-full px-2.5 py-1 text-xs font-bold " +
              (restored ? "bg-emerald-100 text-emerald-800" : "bg-slate-100 text-slate-700")}>{resultLabel}</span>
          </div>
          <dl className="grid min-w-0 flex-1 grid-cols-2 gap-3 lg:grid-cols-4">
            <ResultMetric title="p95 응답 시간" before={formatLatency(before?.p95_ms)} after={formatLatency(after?.p95_ms)}
              change={latencyChange} lowerIsBetter />
            <ResultMetric title="유효 응답률" before={formatRate(before?.valid_rate)} after={formatRate(after?.valid_rate)}
              change={rateChange} changeUnit="%p" />
            {latencyTrial ? <ResultMetric title="DB 응답 시간 P95" before={formatLatency(before?.db_p95_ms)} after={formatLatency(after?.db_p95_ms)} /> : <ResultMetric title={trial?.scenario === "A2" || trial?.scenario === "C" ? "공급원 최대 동시 처리 수" : "모의 공급원 호출 수"}
              before={String((trial?.scenario === "A2" || trial?.scenario === "C" ? before?.peak : before?.provider_calls) ?? "—")}
              after={String((trial?.scenario === "A2" || trial?.scenario === "C" ? after?.peak : after?.provider_calls) ?? "—")} />}
            <div className="border-l border-slate-200 pl-3">
              <dt className="text-xs text-slate-600">감지부터 검증 종료까지</dt>
              <dd className="mt-1 text-sm font-extrabold tabular-nums">{completedSeconds == null ? "—" :
                completedSeconds >= 60 ? Math.floor(completedSeconds / 60) + "분 " + completedSeconds % 60 + "초" : completedSeconds + "초"}</dd>
            </div>
          </dl>
          {incident && <button type="button" className={compactButton} aria-expanded={showDetails}
            onClick={() => setShowDetails(!showDetails)}>{showDetails ? "상세 닫기" : "상세 기록 보기"}</button>}
        </div>
        {showDetails && incident && <div className="space-y-3 border-t border-slate-200 pt-3">
          <RecoveryTrace incident={incident} />
          {incident.metrics_after?.action_counts && <p className="text-xs">{formatActionCounts(incident.metrics_after.action_counts)}</p>}
          <IncidentDetail incident={incident} />
        </div>}
      </section>
    </div>
  );
}

function ResultMetric({ title, before, after, change, changeUnit = "%", lowerIsBetter = false }: {
  title: string; before: string; after: string; change?: number | null; changeUnit?: string; lowerIsBetter?: boolean;
}) {
  const improved = change != null && (lowerIsBetter ? change < 0 : change > 0);
  return <div className="border-l border-slate-200 pl-3">
    <dt className="text-xs text-slate-600">{title}</dt>
    <dd className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-sm font-extrabold tabular-nums">
      <span>{before === "—" && after === "—" ? "—" : <>{before} <span aria-label="복구 후" className="text-slate-500">→</span> {after}</>}</span>
      {change != null && Math.abs(change) >= .05 && <span className={"rounded-full px-2 py-0.5 text-[11px] font-bold " +
        (improved ? "bg-emerald-100 text-emerald-800" : "bg-rose-50 text-rose-800")}>
        {change > 0 ? "+" : "−"}{Math.abs(change).toFixed(1)}{changeUnit}
      </span>}
    </dd>
  </div>;
}

function RecoveryTrace({ incident }: { incident?: IncidentDetails }) {
  const plans = incident?.recovery_plans ?? [];
  const strategy = (action?: string | null) => label(action, actions);
  const selected = plans.filter(plan => plan.action && plan.policy_verdict === "allowed");
  const rows = (incident?.status_history ?? []).flatMap(event => {
    const plan = event.ref_id ? plans.find(item => item.attempt_id === event.ref_id || item.plan_id === event.ref_id) : undefined;
    const attempt = incident?.recovery_attempts.find(item => item.attempt_id === event.ref_id);
    const action = attempt?.action ?? plan?.action;
    switch (event.note) {
      case "detected": return [{ event, text: "장애 감지", result: "감지 완료", detail: incident?.detection_rule }];
      case "diagnosis_recorded": return [{ event, text: "원인 진단", result: "완료",
        detail: incident?.diagnosis?.hypotheses?.filter(item => typeof item === "string").join(" ") }];
      case "reserved": return [{ event, text: action ? strategy(action) + " 선택" : "복구 전략 선택",
        result: "정책 허용", detail: plan?.reasons.join(" ") }];
      case "applied": return [{ event, text: action ? strategy(action) + " 적용" : "복구 조치 적용", result: "완료", detail: undefined }];
      case "validated": return [{ event, text: action ? strategy(action) + " 재검증" : "복구 결과 재검증",
        result: attempt?.validation_result === "no_effect" ? "기준 미달" : label(attempt?.validation_result, validations),
        detail: attempt?.after_metrics ? (incident?.route_recovery_comparison
          ? `공급원 재검증 p95 ${attempt.after_metrics.p95_ms == null ? "산출 불가" : formatLatency(attempt.after_metrics.p95_ms)} · 귀가 경로 지표는 관측 창별 비교 참고`
          : `p95 ${formatLatency(attempt.after_metrics.p95_ms)} · 유효 응답률 ${formatRate(attempt.after_metrics.valid_route_rate)}`) : undefined }];
      case "closed": return [{ event, text: "시험 사건 종료", result: label(incident?.final_mode, outcomes), detail: undefined }];
      default: return [];
    }
  });
  return <section aria-label="복구 실행 트레이스" className={panelClass}>
    <h2 className="text-lg font-bold">복구 실행 트레이스</h2>
    <p className="mb-2 text-sm"><strong>선택한 복구 전략</strong> {selected.length
      ? selected.map(plan => strategy(plan.action)).join(" → ") : "선택된 전략 없음"}</p>
    {rows.length ? <div className="max-h-52 overflow-auto">
      <table className="w-full table-fixed text-left text-sm">
        <colgroup><col className="w-12" /><col /><col className="w-24 sm:w-32" /></colgroup>
        <thead className="text-xs text-slate-600">
          <tr><th scope="col" className="py-2">순서</th><th scope="col" className="py-2 pr-3">처리 내용</th><th scope="col" className="py-2">결과</th></tr>
        </thead>
        <tbody className="divide-y border-t border-line-light">
          {rows.map(({ event, text, result, detail }, index) => <tr key={event.at + index} className="align-top">
            <td className="py-2 tabular-nums text-slate-600">{index + 1}</td>
            <td className="break-words py-2 pr-3">{detail ? <details>
              <summary className="cursor-pointer">{text}</summary>
              <p className="mt-1 text-xs text-slate-600">{detail}</p>
            </details> : text}</td>
            <td className="break-words py-2 text-left">{result}</td>
          </tr>)}
        </tbody>
      </table>
    </div> : <p className="text-sm text-slate-600">저장된 복구 트레이스가 없습니다.</p>}
  </section>;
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
  const recordedScenario = incident.metrics_baseline?.festival_demo;
  const scenarioName = Object.entries(demoTypes).find(([id]) => id === recordedScenario)?.[1];
  const failureCounts = Object.entries(incident.detection?.failures ?? {});
  const hypotheses = (incident.diagnosis?.hypotheses ?? []).filter((item): item is string => typeof item === "string");
  const comparison = incident.route_recovery_comparison;
  const detectionEvidence = <>
      {incident.metrics_before.early_warning?.lead_seconds != null && (
        <p className="text-sm font-semibold text-amber-800">
          장애 감지 {incident.metrics_before.early_warning.lead_seconds}초 전 조짐 발견
          {" · "}{displayTime(incident.metrics_before.early_warning.at)}
        </p>
      )}
      <p className="text-sm">{incident.detection_rule}</p>
      {failureCounts.length > 0 ? (
        <p className="text-sm">{failureCounts.map(([kind, count]) => label(kind, providerSignals) + " " + count + "건").join(" · ")}
          {!comparison && incident.detection?.route_p95_ms != null && " · 귀가 경로 p95 " + formatLatency(incident.detection.route_p95_ms)}</p>
      ) : incident.detection && (
        <p className="text-sm">완료 표본 {incident.detection.sample_count ?? "—"}건 · 기준 초과 {incident.detection.threshold_exceeded_for_s ?? "—"}초 · 근거 지표 {incident.detection.evidence_refs?.length ?? 0}개</p>
      )}
  </>;
  return (
    <section aria-label="사건 상세" className="space-y-3">
      <h3 className="font-bold">{label(incident.failure_domain, domains)} · {label(incident.status, states)}{incident.test_mode && " · 시험 사건"}</h3>
      {scenarioName && <p className="text-sm">{scenarioName}</p>}
      <p className="break-all text-sm">사건 ID {incident.incident_id}</p>
      {incident.final_mode && <p className="text-sm font-semibold">최종 결과 {label(incident.final_mode, outcomes)}</p>}
      {comparison ? <section aria-label="공급원 감지 근거" className="space-y-2 rounded-xl border border-slate-200 bg-white p-3">
        <h4 className="text-sm font-bold">공급원 감지 근거</h4>
        <p className="text-xs text-slate-600">측정 대상: 장애를 감지한 외부 공급원</p>
        {detectionEvidence}
        <p className="text-sm">공급원 감지 p95 {incident.detection?.p95_ms == null ? "산출 불가" : formatLatency(incident.detection.p95_ms)}</p>
      </section> : <><h4 className="text-sm font-bold">감지 근거</h4>{detectionEvidence}</>}
      <div className="grid gap-2 text-sm sm:grid-cols-2">
        <p>감지 {displayTime(incident.detected_at)}</p>
        <p>종료 {displayTime(incident.closed_at)}</p>
        {!comparison && <>
          <p>복구 전 p95 {incident.metrics_before.p95_ms == null ? "—" : `${incident.metrics_before.p95_ms} ms`}</p>
          <p>복구 후 p95 {incident.metrics_after?.p95_ms == null ? "—" : `${incident.metrics_after.p95_ms} ms`}</p>
        </>}
      </div>
      {comparison && <RouteRecoveryComparison comparison={comparison} />}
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
