"use client";

import { useSyncExternalStore } from "react";
import { getKakaoJsKey, getKakaoSdkCheckSnapshot, subscribeKakaoSdkCheck } from "@/lib/kakao";
import { displayTime, panelClass, ResourceView, secondaryButton, useAdminResource } from "../management/ManagementControls";

const modes = {
  live: "실제 API 사용",
  mock: "모의 사용",
  not_configured: "미설정",
  unused: "미설정",
  worker: "실제 API 사용",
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

const requestTiming: Record<string, { label: string; automatic?: true; cadence?: string }> = {
  tourapi: {
    label: "예약된 전국 축제 수집 작업이 실행될 때",
    automatic: true,
    cadence: "하루 1회 · 오전 6시 이후",
  },
  seoul_culture: {
    label: "예약된 서울 축제 수집 작업이 실행될 때",
    automatic: true,
    cadence: "자동 수집을 켜면 하루 1회 · 오전 6시 이후",
  },
  utic: {
    label: "백엔드가 실행되는 동안 주기적으로 전국 교통 돌발 정보를 갱신할 때",
    automatic: true,
    cadence: "기본 1분마다",
  },
  tmap: { label: "대중교통 귀갓길을 검색할 때" },
  kakao_mobility: { label: "차량·택시 귀갓길을 검색할 때" },
  kakao_places: { label: "주변 편의시설을 조회할 때" },
  seoul_crowd: { label: "인파 혼잡도를 조회하거나 갱신할 때" },
  seoul_road: { label: "지도에서 도로 레이어를 켤 때" },
  seoul_incident: { label: "서울 지역의 교통 돌발을 조회할 때" },
  seoul_bus: { label: "서울 버스 도착 정보를 조회할 때" },
  seoul_elevator: { label: "지하철 승강기 가동 상태를 조회할 때" },
  seoul_subway: { label: "지하철 도착 정보를 조회할 때" },
  tago: { label: "지역 버스 도착 정보를 조회할 때" },
  bus_crowd: { label: "버스가 포함된 경로의 차내 혼잡도를 조회할 때" },
  kma: { label: "축제 날씨를 조회할 때" },
  visit_forecast: { label: "축제 방문 예측을 조회할 때" },
  openai: { label: "챗봇 질문을 처리할 때" },
  kakao_map: { label: "이 브라우저에서 지도 화면을 열 때" },
};

const columns = ["공급원", "사용 기능", "언제 가져오나요?", "사용 방식", "최근 요청 결과"];

type Integration = {
  id: string;
  provider: string;
  feature: string;
  mode: keyof typeof modes;
  observation: Exclude<keyof typeof observations, "disabled">;
  last_checked_at: string | null;
  last_collection_success_at: string | null;
  config_state?: "enabled" | "disabled_by_config" | "missing_config" | "excluded_from_scope";
  call_availability?: "callable" | "quota_exhausted" | "cooldown" | "disabled";
  last_success_at?: string | null;
  error_code?: string | null;
  error_summary?: string | null;
  cooldown_until?: string | null;
};

const configStateLabels: Record<NonNullable<Integration["config_state"]>, string> = {
  enabled: "사용 중",
  disabled_by_config: "의도적 비활성화",
  missing_config: "필수 설정 누락",
  excluded_from_scope: "배포 범위 제외",
};

const availabilityLabels: Record<NonNullable<Integration["call_availability"]>, string> = {
  callable: "호출 가능",
  quota_exhausted: "쿼터 소진 · 호출 차단",
  cooldown: "오류 쿨다운 중",
  disabled: "호출 비활성",
};

export function ApiIntegrationStatus() {
  const { result, reload } = useAdminResource<Integration[]>("/admin/operations/api-status");
  const sdkCheck = useSyncExternalStore(subscribeKakaoSdkCheck, getKakaoSdkCheckSnapshot, () => null);
  const [sdkResult, sdkCheckedAt] = (sdkCheck ?? "").split("|");
  const hasSdkResult = (sdkResult === "success" || sdkResult === "failed")
    && Number.isFinite(Date.parse(sdkCheckedAt));
  const kakaoMap: Integration = {
    id: "kakao_map",
    provider: "카카오 지도 SDK",
    feature: "브라우저 지도",
    mode: getKakaoJsKey() ? "live" : "not_configured",
    observation: hasSdkResult ? sdkResult : "unknown",
    last_checked_at: hasSdkResult ? sdkCheckedAt : null,
    last_collection_success_at: null,
  };

  return (
    <section className={panelClass} aria-labelledby="api-status-title">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 id="api-status-title" className="text-lg font-semibold text-slate-900">API 연동 상태</h1>
          <p className="mt-1 text-sm text-slate-600">
            호출 시점은 실제 API를 켰을 때 기준이며, 저장된 데이터가 있으면 재사용할 수 있습니다.
          </p>
        </div>
        <button type="button" className={secondaryButton} onClick={reload} disabled={!result}>
          새로고침
        </button>
      </div>
      <ResourceView result={result} reload={reload}>
        {(integrations) => {
          const rows = [...integrations, kakaoMap];
          const sections = [
            {
              label: "사용자 요청 없이 자동으로 가져오는 항목",
              rows: rows.filter(({ id }) => requestTiming[id]?.automatic),
            },
            {
              label: "기능을 사용할 때 가져오는 항목",
              rows: rows.filter(({ id }) => !requestTiming[id]?.automatic),
            },
          ];

          return (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[880px] text-left text-sm">
                <thead className="border-y border-slate-200 bg-slate-50 text-slate-700">
                  <tr>
                    {columns.map((heading) => (
                      <th key={heading} scope="col" className="px-3 py-2 font-semibold">{heading}</th>
                    ))}
                  </tr>
                </thead>
                {sections.map((section) => (
                  <tbody key={section.label} className="divide-y divide-slate-100">
                    <tr>
                      <th scope="rowgroup" colSpan={columns.length} className="border-y border-slate-200 bg-slate-50 px-3 py-2 font-semibold text-slate-900">
                        {section.label} · {section.rows.length}개
                      </th>
                    </tr>
                    {section.rows.map((row) => {
                      const timing = requestTiming[row.id];
                      const enabled = row.mode === "live" || row.mode === "worker";
                      const status = observations[enabled ? row.observation : "disabled"];
                      const collection = row.id === "tourapi" || row.id === "seoul_culture";
                      const label = row.observation === "partial" && !collection && enabled
                        ? "이전 데이터 사용"
                        : status.label;
                      const checkedAt = row.last_checked_at ?? (
                        row.observation === "success" ? row.last_collection_success_at : null
                      );
                      const lastSuccessAt = row.last_success_at ?? row.last_collection_success_at;
                      const configStateLabel = row.config_state
                        ? (row.id === "visit_forecast" && row.config_state === "excluded_from_scope"
                          ? "사용자 기능 미제공 · 배포 범위 제외"
                          : configStateLabels[row.config_state])
                        : null;
                      const modeLabel = configStateLabel && row.config_state !== "enabled"
                        ? `${modes[row.mode]} · ${configStateLabel}`
                        : modes[row.mode];
                      const availabilityBadge = row.call_availability && row.call_availability !== "callable" && row.call_availability !== "disabled"
                        ? availabilityLabels[row.call_availability]
                        : null;
                      return (
                        <tr key={row.id}>
                          <th scope="row" className="px-3 py-3 font-medium text-slate-900">{row.provider}</th>
                          <td className="px-3 py-3 text-slate-700">{row.feature}</td>
                          <td className="px-3 py-3 text-slate-700">
                            {timing?.label ?? "—"}
                            {timing?.cadence ? (
                              <span className="mt-0.5 block text-xs font-medium text-slate-600">{timing.cadence}</span>
                            ) : null}
                          </td>
                          <td className="px-3 py-3 text-slate-700">{modeLabel}</td>
                          <td className="px-3 py-3 text-slate-700">
                            <span className="inline-flex items-center gap-2">
                              <span aria-hidden="true" className={`h-2.5 w-2.5 shrink-0 rounded-full ${status.color}`} />
                              {label}
                            </span>
                            {availabilityBadge ? (
                              <span className="block pl-[18px] text-xs font-medium text-amber-700">
                                {availabilityBadge}
                              </span>
                            ) : null}
                            {row.error_summary ? (
                              <span className="block pl-[18px] text-xs text-red-700">
                                사유 · {row.error_summary}{row.error_code ? ` (${row.error_code})` : ""}
                              </span>
                            ) : null}
                            {enabled && checkedAt ? (
                              <span className="block pl-[18px] text-xs text-slate-500">
                                {displayTime(checkedAt)}
                              </span>
                            ) : null}
                            {enabled && lastSuccessAt && (row.observation === "failed" || row.call_availability === "quota_exhausted") ? (
                              <span className="block pl-[18px] text-xs text-slate-500">
                                마지막 성공 · {displayTime(lastSuccessAt)}
                              </span>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                ))}
              </table>
            </div>
          );
        }}
      </ResourceView>
    </section>
  );
}
