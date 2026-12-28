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

interface Trial {
  trial_id: string;
  status: keyof typeof results;
  flow: keyof typeof flows;
  started_at: string;
  released_at: string | null;
  verified: boolean;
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
        if (!items.length) return <p className="text-sm text-slate-600">저장된 F-1 종료 기록이 없습니다.</p>;
        return (
          <ul className="divide-y divide-slate-100">
            {items.map((trial) => (
              <li key={trial.trial_id} className="flex flex-wrap items-start justify-between gap-2 py-3">
                <div>
                  <p className="font-semibold">F-1. DB 응답 지연 · {results[trial.status]}</p>
                  <p className="text-sm text-slate-600">
                    {flows[trial.flow]} · 시험 시작 {displayTime(trial.started_at)}
                    {trial.released_at && <> · 장애 해제 {displayTime(trial.released_at)}</>}
                  </p>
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
