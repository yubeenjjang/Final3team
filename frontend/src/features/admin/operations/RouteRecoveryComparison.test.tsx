import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiGet } from "@/lib/api/client";
import { IncidentList, RecoveryMonitoring } from "./RecoveryMonitoring";
import { RouteRecoveryComparison, type RouteRecoveryComparisonData } from "./RouteRecoveryComparison";

vi.mock("@/lib/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()), apiGet: vi.fn(),
}));

const comparison: RouteRecoveryComparisonData = {
  window_seconds: 10,
  before: [
    { window_at: "2026-12-29T03:00:00Z", p95_ms: null, valid_route_rate: 0,
      offered_requests: 10, valid_completed_count: 0, has_latency_samples: false },
    { window_at: "2026-12-29T03:00:10Z", p95_ms: 6000, valid_route_rate: 0.5,
      offered_requests: 10, valid_completed_count: 5, has_latency_samples: true },
  ],
  after: [
    { window_at: "2026-12-29T03:00:30Z", p95_ms: 450, valid_route_rate: 1,
      offered_requests: 10, valid_completed_count: 10, has_latency_samples: true },
    { window_at: "2026-12-29T03:00:40Z", p95_ms: 390.5, valid_route_rate: 1,
      offered_requests: 10, valid_completed_count: 10, has_latency_samples: true },
  ],
  after_observation_limited: true,
};
const incident = {
  incident_id: "inc_d005", failure_domain: "route_upstream", status: "closed",
  detected_at: "2026-12-29T03:00:20Z", closed_at: "2026-12-29T03:00:50Z",
  detection_rule: "공급원 오류 연속 감지", test_mode: true, final_mode: "normal_recovered", mttr_s: 30,
  metrics_baseline: { festival_demo: "DEMO_B1" },
  metrics_before: { p95_ms: 7200, offered_requests: 10, valid_route_rate: 0.5 },
  metrics_after: { p95_ms: 50, offered_requests: 10, valid_route_rate: 1 },
  detection: { p95_ms: 9500, route_p95_ms: 88888, failures: { connect: 3 }, sample_count: 3 },
  diagnosis: null, recovery_plans: [], recovery_attempts: [], status_history: [], agent_runs: [],
};

beforeEach(() => { vi.mocked(apiGet).mockReset(); });
afterEach(cleanup);

async function openIncident(extra: Record<string, unknown> = {}) {
  vi.mocked(apiGet).mockImplementation(async (path: string) => path === "/admin/incidents"
    ? { items: [incident], total: 1, page_size: 20 } : { ...incident, ...extra });
  render(<IncidentList />);
  fireEvent.click(await screen.findByRole("button", { name: "상세" }));
  return screen.findByRole("region", { name: "사건 상세" });
}

it("separates provider detection from each actual route recovery observation", async () => {
  await openIncident({ route_recovery_comparison: comparison });
  const provider = screen.getByRole("region", { name: "공급원 감지 근거" });
  expect(within(provider).getByText("공급원 감지 p95 9,500 ms")).toBeInTheDocument();
  expect(provider).not.toHaveTextContent("88,888");
  const routes = screen.getByRole("region", { name: "귀가 경로 복구 전후 지표" });
  expect(routes).not.toHaveTextContent("9,500 ms");
  expect(screen.queryByText("복구 전 p95 7200 ms")).toBeNull();
  expect(screen.queryByText("복구 후 p95 50 ms")).toBeNull();
  const before = within(routes).getByRole("table", { name: "복구 전 · 10초 관측 창별" });
  const after = within(routes).getByRole("table", { name: "복구 후 · 10초 관측 창별" });
  expect(within(before).getAllByRole("row")).toHaveLength(3);
  expect(within(before).getByText("6,000 ms")).toBeInTheDocument();
  expect(within(before).getByText("산출 불가")).toBeInTheDocument();
  expect(within(before).getByText("0%")).toBeInTheDocument();
  expect(within(before).getByText("50%")).toBeInTheDocument();
  expect(within(before).getByText(/12:00:10/)).toBeInTheDocument();
  expect(within(after).getByText("390.5 ms")).toBeInTheDocument();
  expect(within(after).getAllByText("100%")).toHaveLength(2);
  expect(within(routes).getByRole("note")).toHaveTextContent("단기 관측 결과");
});

it.each([undefined, null])("preserves legacy incident metrics with comparison=%s", async value => {
  await openIncident(value === undefined ? {} : { route_recovery_comparison: value });
  expect(screen.getByRole("heading", { name: "감지 근거" })).toBeInTheDocument();
  expect(screen.getByText("복구 전 p95 7200 ms")).toBeInTheDocument();
  expect(screen.getByText("복구 후 p95 50 ms")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "귀가 경로 복구 전후 지표" })).toBeNull();
});

it("keeps F-1's existing incident display when the comparison is null", async () => {
  await openIncident({ metrics_baseline: { festival_demo: "DEMO_F1" }, route_recovery_comparison: null });
  expect(screen.getByText("F-1. DB 응답 지연")).toBeInTheDocument();
  expect(screen.getByText("복구 전 p95 7200 ms")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

it("labels unavailable provider detection latency without borrowing a route window value", async () => {
  await openIncident({ detection: { ...incident.detection, p95_ms: null }, route_recovery_comparison: comparison });
  expect(screen.getByRole("region", { name: "공급원 감지 근거" })).toHaveTextContent("공급원 감지 p95 산출 불가");
});

it("shows empty before/after data without inventing zero metrics or a recovery verdict", () => {
  render(<RouteRecoveryComparison comparison={{ ...comparison, before: [], after: [] }} />);
  expect(screen.getByText("복구 전 관측 데이터가 없습니다.")).toBeInTheDocument();
  expect(screen.getByText("복구 후 관측 데이터가 없습니다.")).toBeInTheDocument();
  expect(screen.queryByText("0 ms")).toBeNull();
  expect(screen.queryByText("0%")).toBeNull();
});

it("only shows the limited-observation warning when the API flag is true", () => {
  render(<RouteRecoveryComparison comparison={{ ...comparison, after_observation_limited: false }} />);
  expect(screen.queryByRole("note")).toBeNull();
});

it("preserves valid zero measurements and marks null or missing latency samples unavailable", () => {
  render(<RouteRecoveryComparison comparison={{ ...comparison, before: [
    { ...comparison.before[0], p95_ms: 0, has_latency_samples: true },
    { ...comparison.before[1], p95_ms: 1234, has_latency_samples: false, valid_route_rate: null },
  ] }} />);
  const before = screen.getByRole("table", { name: "복구 전 · 10초 관측 창별" });
  expect(within(before).getByText("0 ms")).toBeInTheDocument();
  expect(within(before).getByText("0%")).toBeInTheDocument();
  expect(within(before).getAllByText("산출 불가")).toHaveLength(2);
  expect(within(before).queryByText("1,234 ms")).toBeNull();
});


it("labels provider revalidation in the trial trace instead of mixing it with route recovery rates", async () => {
  const at = "2026-12-29T03:00:50Z";
  const details = { ...incident, route_recovery_comparison: comparison,
    recovery_attempts: [{ attempt_id: "ra_d005", action: "fallback_provider_switch", validation_result: "improved",
      validated_at: at, rollback_reason: null, after_metrics: { p95_ms: 50, valid_route_rate: 1 } }],
    status_history: [{ from: "validating", to: "closed", note: "validated", ref_id: "ra_d005", at }],
  };
  vi.mocked(apiGet).mockImplementation(async (path: string) => path.endsWith("/local-recovery-trial") ? {
    mode: "worker", available: true, model_available: false, supported_scenarios: ["DEMO_B1"],
    trial: { trial_id: "trial_d005", status: "completed", scenario: "DEMO_B1", judge_mode: "rules",
      incident_id: incident.incident_id, released_at: at, release_reason: "completed", injected_at: incident.detected_at,
      series: [
        { at: incident.detected_at, phase: "fault", p95_ms: 6000, valid_rate: 0.5, offered_requests: 10, window_seconds: 10 },
        { at, phase: "after_action", p95_ms: 400, valid_rate: 1, offered_requests: 10, window_seconds: 10 },
      ], incident_detail: details },
  } : { items: [], total: 0, page_size: 20 });
  render(<RecoveryMonitoring />);
  fireEvent.click(await screen.findByRole("button", { name: "상세 기록 보기" }));
  expect(screen.getByText("공급원 재검증 p95 50 ms · 귀가 경로 지표는 관측 창별 비교 참고")).toBeInTheDocument();
  expect(screen.getByRole("table", { name: "복구 후 · 10초 관측 창별" })).toHaveTextContent("390.5 ms");
});
