"use client";

import { ResourceView, displayTime, panelClass, useAdminResource } from "../management/ManagementControls";

const results = {
  completed: "완주",
  stopped: "강제 중단",
  expired: "시간 만료",
  failed: "실패",
};
const flows = {
  warning: "조짐 후 정상화",
  full: "조짐 후 장애 발생",
  sudden: "조짐 없이 장애 발생",
};

const scenarios: Record<string, string> = {
  A1: "A-1. 동일 요청 폭주",
  DEMO_A1: "A-2-1. 여러 목적지 귀가 요청 폭주 · 높음",
  DEMO_A2: "A-2-2. 여러 목적지 귀가 요청 폭주 · 매우 높음",
  DEMO_B1: "B-1. 주 길찾기 API 장애 · 대체 API 전환",
  DEMO_B2: "B-2. 혼잡 정보 API 일부 장애",
  DEMO_C1: "C-1. 귀가 요청 폭주 + 주 길찾기 API 장애",
  DEMO_C2: "C-2. 귀가 요청 폭주 + 혼잡 정보 API 일부 장애",
  DEMO_D1: "D-1. 사용자 응답 지연",
  DEMO_F1: "F-1. DB 응답 지연",
};

interface Trial {
  trial_id: string;
  scenario?: string;
  incident_id?: string | null;
  status: keyof typeof results;
  flow: keyof typeof flows;
  started_at: string;
  released_at: string | null;
  verified: boolean;
  incident_detail?: {
    status_history?: { at: string; to: string; note?: string | null }[];
    diagnosis?: { agent_run_id?: string | null } | null;
    final_mode?: string | null;
  } | null;
}

export function WorkerTrialHistory() {
  const history = useAdminResource<{ available: boolean; items: Trial[] }>(
    "/admin/operations/local-recovery-trial/history",
  );

  return (
    <section className={panelClass} aria-labelledby="worker-trial-history-title">
      <h2 id="worker-trial-history-title" className="text-lg font-bold">AWS 격리 워커 시험 기록</h2>
      <ResourceView {...history}>{({ available, items }) => {
        if (!available) return <p className="text-sm text-slate-600">AWS 격리 워커가 연결되지 않았습니다.</p>;
        if (!items.length) return <p className="text-sm text-slate-600">저장된 AWS 격리 워커 시험 기록이 없습니다.</p>;
        return (
          <ul className="divide-y divide-slate-100">
            {items.map((trial) => (
              <li key={trial.trial_id} className="flex flex-wrap items-start justify-between gap-2 py-3">
                <div>
                  <p className="font-semibold">{scenarios[trial.scenario ?? "DEMO_F1"] ?? trial.scenario} · {results[trial.status]}</p>
                  <p className="text-sm text-slate-600">
                    {flows[trial.flow]} · 시험 시작 {displayTime(trial.started_at)}
                    {trial.released_at && <> · 장애 해제 {displayTime(trial.released_at)}</>}
                  </p>
                  {trial.incident_id && <p className="break-all text-sm text-slate-600">사건 ID {trial.incident_id}</p>}
                  {!!trial.incident_detail?.status_history?.length && (
                    <details className="mt-2 text-sm">
                      <summary className="cursor-pointer font-semibold">복구 단계 상세</summary>
                      <ol className="mt-2 space-y-1 pl-1">
                        {trial.incident_detail.status_history.map((event, index) => (
                          <li key={String(index)}>{displayTime(event.at)} · {event.note ?? event.to}</li>
                        ))}
                      </ol>
                      <p>최종 결과 {trial.incident_detail.final_mode ?? "미확인"}</p>
                      {trial.incident_detail.diagnosis?.agent_run_id && <p>진단 실행 ID {trial.incident_detail.diagnosis.agent_run_id}</p>}
                    </details>
                  )}
                </div>
                {trial.verified && trial.status === "completed" && (
                  <span className="rounded-full bg-emerald-50 px-2 py-1 text-xs font-semibold text-emerald-800">
                    복구 재검증 완료
                  </span>
                )}
              </li>
            ))}
          </ul>
        );
      }}</ResourceView>
    </section>
  );
}
