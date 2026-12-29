import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiIntegrationStatus } from "./ApiIntegrationStatus";

const mockUseAdminResource = vi.fn();

vi.mock("../management/ManagementControls", () => ({
  displayTime: (v: string) => v,
  panelClass: "",
  secondaryButton: "",
  ResourceView: ({ result, children }: { result: { data: unknown }; children: (data: unknown) => unknown }) =>
    result?.data ? children(result.data) : null,
  useAdminResource: (...args: unknown[]) => mockUseAdminResource(...args),
}));

vi.mock("@/lib/kakao", () => ({
  getKakaoJsKey: () => "public-js-key",
  getKakaoSdkCheckSnapshot: () => null,
  subscribeKakaoSdkCheck: () => () => {},
}));

describe("ApiIntegrationStatus", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders enriched states (quota exhausted, cooldown, disabled, excluded, sanitized error) and keeps legacy response compatibility", () => {
    mockUseAdminResource.mockReturnValue({
      reload: vi.fn(),
      result: {
        data: [
          {
            id: "tmap",
            provider: "TMAP",
            feature: "대중교통 귀가 경로",
            mode: "live",
            observation: "success",
            last_checked_at: "2026-12-29T05:36:22+00:00",
            last_collection_success_at: null,
            config_state: "enabled",
            call_availability: "quota_exhausted",
            last_success_at: "2026-12-29T05:36:22+00:00",
          },
          {
            id: "utic",
            provider: "UTIC",
            feature: "전국 교통 돌발",
            mode: "live",
            observation: "failed",
            last_checked_at: "2026-12-29T11:12:37+00:00",
            last_collection_success_at: null,
            config_state: "enabled",
            call_availability: "cooldown",
            error_code: "ip_not_allowed",
            error_summary: "허용 IP 미등록",
          },
          {
            id: "seoul_elevator",
            provider: "서울교통공사",
            feature: "지하철 승강기 가동현황",
            mode: "not_configured",
            observation: "unknown",
            last_checked_at: null,
            last_collection_success_at: null,
            config_state: "disabled_by_config",
            call_availability: "disabled",
          },
          {
            id: "seoul_culture",
            provider: "서울시 문화행사",
            feature: "서울 축제 수집",
            mode: "worker",
            observation: "unknown",
            last_checked_at: null,
            last_collection_success_at: null,
            config_state: "excluded_from_scope",
            call_availability: "disabled",
          },
          {
            id: "visit_forecast",
            provider: "한국관광공사",
            feature: "방문 예측",
            mode: "mock",
            observation: "unknown",
            last_checked_at: null,
            last_collection_success_at: null,
            config_state: "excluded_from_scope",
            call_availability: "disabled",
          },
          // Legacy response without any new optional fields
          {
            id: "kma",
            provider: "기상청",
            feature: "축제 날씨",
            mode: "live",
            observation: "success",
            last_checked_at: "2026-12-29T08:37:03+00:00",
            last_collection_success_at: null,
          },
        ],
      },
    });

    render(<ApiIntegrationStatus />);

    expect(screen.getByText("쿼터 소진 · 호출 차단")).toBeInTheDocument();
    expect(screen.getByText("오류 쿨다운 중")).toBeInTheDocument();
    expect(screen.getByText("사유 · 허용 IP 미등록 (ip_not_allowed)")).toBeInTheDocument();
    expect(screen.getByText(/의도적 비활성화/)).toBeInTheDocument();
    expect(screen.getByText("실제 API 사용 · 배포 범위 제외")).toBeInTheDocument();
    expect(screen.getByText("모의 사용 · 사용자 기능 미제공 · 배포 범위 제외")).toBeInTheDocument();
    expect(screen.getByText("기상청")).toBeInTheDocument();
  });

  it("distinguishes live mode from excluded_from_scope label for visit_forecast", () => {
    mockUseAdminResource.mockReturnValue({
      reload: vi.fn(),
      result: {
        data: [
          {
            id: "visit_forecast",
            provider: "한국관광공사",
            feature: "방문 예측",
            mode: "live",
            observation: "unknown",
            last_checked_at: null,
            last_collection_success_at: null,
            config_state: "excluded_from_scope",
            call_availability: "callable",
          },
        ],
      },
    });

    render(<ApiIntegrationStatus />);

    expect(screen.getByText("실제 API 사용 · 사용자 기능 미제공 · 배포 범위 제외")).toBeInTheDocument();
  });
});
