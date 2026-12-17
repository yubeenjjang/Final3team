"use client";

import { getKakaoJsKey } from "@/lib/kakao";
import { displayTime, panelClass, ResourceView, secondaryButton, useAdminResource } from "../management/ManagementControls";

const modes = {
  live: "실제 연동 설정",
  mock: "모의 모드",
  not_configured: "미설정",
  unused: "미사용",
  worker: "별도 작업 환경",
};

const observations = {
  unknown: "확인 이력 없음",
  running: "수집 중",
  success: "수집 성공",
  partial: "일부 수집 성공",
  failed: "수집 실패",
  unavailable: "기록 조회 불가",
};

type Integration = {
  id: string;
  provider: string;
  feature: string;
  mode: keyof typeof modes;
  observation: keyof typeof observations;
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
    last_collection_success_at: null,
  };

  return (
    <section className={panelClass} aria-labelledby="api-status-title">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 id="api-status-title" className="text-lg font-semibold text-slate-900">API 연동 상태</h1>
          <p className="mt-1 text-sm text-slate-600">현재 설정과 저장된 수집 기록을 표시합니다.</p>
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
                  {["공급원", "사용 기능", "실행 모드", "최근 확인 결과", "마지막 수집 성공"].map((heading) => (
                    <th key={heading} scope="col" className="px-3 py-2 font-semibold">{heading}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {[...integrations, kakaoMap].map((row) => (
                  <tr key={row.id}>
                    <th scope="row" className="px-3 py-3 font-medium text-slate-900">{row.provider}</th>
                    <td className="px-3 py-3 text-slate-700">{row.feature}</td>
                    <td className="px-3 py-3 text-slate-700">{modes[row.mode]}</td>
                    <td className="px-3 py-3 text-slate-700">{observations[row.observation]}</td>
                    <td className="whitespace-nowrap px-3 py-3 text-slate-700">
                      {displayTime(row.last_collection_success_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </ResourceView>
    </section>
  );
}
