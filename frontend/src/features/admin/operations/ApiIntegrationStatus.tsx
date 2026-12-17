"use client";

import { getKakaoJsKey } from "@/lib/kakao";
import { displayTime, panelClass, ResourceView, secondaryButton, useAdminResource } from "../management/ManagementControls";

const modes = {
  live: "실제 API 사용",
  mock: "모의 모드",
  not_configured: "미설정",
  unused: "미사용",
  worker: "별도 작업에서 사용",
};

const observations = {
  unknown: { label: "아직 확인 안 됨", color: "border border-slate-400" },
  running: { label: "가져오는 중", color: "border border-slate-400" },
  success: { label: "불러오기 성공", color: "bg-emerald-600" },
  partial: { label: "일부만 가져옴", color: "bg-amber-500" },
  failed: { label: "불러오기 실패", color: "bg-red-600" },
  unavailable: { label: "기록 조회 불가", color: "border border-slate-400" },
  disabled: { label: "사용 안 함", color: "bg-slate-400" },
};

type Integration = {
  id: string;
  provider: string;
  feature: string;
  mode: keyof typeof modes;
  observation: Exclude<keyof typeof observations, "disabled">;
  last_checked_at: string | null;
  last_collection_success_at: string | null;
};

export function ApiIntegrationStatus() {
  const { result, reload } = useAdminResource<Integration[]>("/admin/operations/api-status");
  const kakaoMap: Integration = {
    id: "kakao_map",
    provider: "카카오 지도 SDK",
    feature: "브라우저 지도",
    mode: getKakaoJsKey() ? "live" : "not_configured",
    observation: "unknown",
    last_checked_at: null,
    last_collection_success_at: null,
  };

  return (
    <section className={panelClass} aria-labelledby="api-status-title">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 id="api-status-title" className="text-lg font-semibold text-slate-900">API 연동 상태</h1>
          <p className="mt-1 text-sm text-slate-600">사용 설정과 마지막으로 기록된 요청 결과를 표시합니다.</p>
        </div>
        <button type="button" className={secondaryButton} onClick={reload} disabled={!result}>
          새로고침
        </button>
      </div>
      <ResourceView result={result} reload={reload}>
        {(integrations) => (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] text-left text-sm">
              <thead className="border-y border-slate-200 bg-slate-50 text-slate-700">
                <tr>
                  {["공급원", "사용 기능", "사용 방식", "최근 요청 결과", "마지막 수집 성공"].map((heading) => (
                    <th key={heading} scope="col" className="px-3 py-2 font-semibold">{heading}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {[...integrations, kakaoMap].map((row) => {
                  const enabled = row.mode === "live" || row.mode === "worker";
                  const status = observations[enabled ? row.observation : "disabled"];
                  const collection = row.id === "tourapi" || row.id === "seoul_culture";
                  const label = row.observation === "partial" && !collection && enabled
                    ? "이전 데이터 사용"
                    : status.label;
                  return (
                    <tr key={row.id}>
                      <th scope="row" className="px-3 py-3 font-medium text-slate-900">{row.provider}</th>
                      <td className="px-3 py-3 text-slate-700">{row.feature}</td>
                      <td className="px-3 py-3 text-slate-700">{modes[row.mode]}</td>
                      <td className="px-3 py-3 text-slate-700">
                        <span className="inline-flex items-center gap-2">
                          <span aria-hidden="true" className={`h-2.5 w-2.5 shrink-0 rounded-full ${status.color}`} />
                          {label}
                        </span>
                        {enabled && row.last_checked_at ? (
                          <span className="block pl-[18px] text-xs text-slate-500">
                            {displayTime(row.last_checked_at)}
                          </span>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3 py-3 text-slate-700">
                        {displayTime(row.last_collection_success_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </ResourceView>
    </section>
  );
}
