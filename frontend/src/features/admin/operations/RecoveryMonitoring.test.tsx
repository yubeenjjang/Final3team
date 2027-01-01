import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { RecoveryMonitoring } from "./RecoveryMonitoring";

const { apiGet, apiPost } = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn() }));
vi.mock("@/lib/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  apiGet,
  apiPost,
}));

it("shows isolated worker charts and trial evidence without querying the live incident", async () => {
  const path = "/admin/operations/local-recovery-trial";
  const at = new Date().toISOString();
  const before = new Date(Date.now() - 10_000).toISOString();
  const scenarios = ["A1", "DEMO_A1", "DEMO_A2", "DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2", "DEMO_D1", "DEMO_F1"];
  const initial = { mode: "worker", available: true, model_available: false, supported_scenarios: scenarios, trial: null };
  const point = { valid_rate: 1, offered_requests: 4, window_seconds: 10, provider_calls: 4, peak: 4 };
  const trial = {
    trial_id: "trial-1", status: "completed", scenario: "A1", judge_mode: "rules",
    incident_id: "inc_trial", released_at: at, release_reason: "completed", injected_at: before,
    series: [
      { ...point, at: before, phase: "fault", p95_ms: 4200 },
      { ...point, at, phase: "after_action", p95_ms: 250 },
    ],
    incident_detail: {
      incident_id: "inc_trial", final_mode: "normal_recovered", detected_at: before, closed_at: at,
      detection: null, metrics_before: {}, metrics_after: null,
      diagnosis: { hypotheses: ["격리 요청에서 동일 경로가 반복됨"] },
      recovery_plans: [{ action: "singleflight_enable", policy_verdict: "allowed", reasons: [] }],
      recovery_attempts: [], agent_runs: [],
      status_history: [{ note: "validated", at }],
    },
  };
  let state: unknown = initial;
  apiGet.mockImplementation(async (route: string) => route === path ? state : { items: [] });
  apiPost.mockImplementation(async () => {
    state = { ...initial, trial };
    return state;
  });

  render(<RecoveryMonitoring />);
  const selector = await screen.findByLabelText("장애 유형");
  expect(within(selector).getAllByRole("option")).toHaveLength(10);
  fireEvent.change(selector, { target: { value: "A1" } });
  fireEvent.click(screen.getByRole("button", { name: "장애 주입 시작" }));
  await waitFor(() => expect(apiPost).toHaveBeenCalledWith(path, expect.objectContaining({ scenario: "A1" })));
  expect(await screen.findByText("격리 요청에서 동일 경로가 반복됨")).toBeVisible();
  expect(within(screen.getByRole("region", { name: "복구 결과" })).getByText("장애 후 정상화")).toBeVisible();
  const charts = screen.getByRole("region", { name: "AWS 워커 시험 지표" });
  expect(within(charts).getAllByRole("img").length).toBeGreaterThan(0);
  expect(apiGet.mock.calls.some(([route]) => route === "/admin/incidents/inc_trial")).toBe(false);
});

it("honors the AWS allowlist and looks up the running F-1 incident by ID", async () => {
  const path = "/admin/operations/local-recovery-trial";
  apiGet.mockClear();
  apiPost.mockClear();
  const initial = {
    available: true, model_available: false,
    allowed_scenarios: ["DEMO_F1"], supported_scenarios: ["A1", "DEMO_F1"], trial: null,
  };
  let state: unknown = initial;
  apiGet.mockImplementation(async (route: string) => route === path ? state : { items: [] });
  apiPost.mockImplementation(async () => {
    state = { ...initial, trial: { trial_id: "f1-1", scenario: "DEMO_F1", status: "running", incident_id: "inc_f1", series: [] } };
    return state;
  });

  render(<RecoveryMonitoring />);
  const selector = await screen.findByLabelText("장애 유형");
  const start = screen.getByRole("button", { name: "장애 주입 시작" });
  expect(within(selector).getByRole("option", { name: /A-1\. 동일 요청 폭주/ })).toBeDisabled();
  expect(within(selector).getByRole("option", { name: "F-1. DB 응답 지연" })).toBeEnabled();
  fireEvent.change(selector, { target: { value: "A1" } });
  expect(start).toBeDisabled();
  fireEvent.change(selector, { target: { value: "DEMO_F1" } });
  expect(start).toBeEnabled();
  fireEvent.click(start);

  await waitFor(() => expect(apiPost).toHaveBeenCalledWith(path, expect.objectContaining({ scenario: "DEMO_F1" })));
  await waitFor(() => expect(apiGet).toHaveBeenCalledWith("/admin/incidents/inc_f1", expect.anything()));
  expect(await screen.findByRole("button", { name: "강제 중단" })).toBeEnabled();
});

it("disables starting every scenario when the AWS allowlist is empty", async () => {
  apiPost.mockClear();
  apiGet.mockImplementation(async (route: string) => route.endsWith("/local-recovery-trial")
    ? { available: true, allowed_scenarios: [], supported_scenarios: ["DEMO_F1"], trial: null }
    : { items: [] });
  render(<RecoveryMonitoring />);
  const selector = await screen.findByLabelText("장애 유형");
  expect(within(selector).getAllByRole("option").every(option => (option as HTMLOptionElement).disabled)).toBe(true);
  const start = screen.getByRole("button", { name: "장애 주입 시작" });
  expect(start).toBeDisabled();
  fireEvent.click(start);
  expect(apiPost).not.toHaveBeenCalled();
});

it("does not show F-1 as recovered when the trial failed", async () => {
  apiGet.mockImplementation(async (route: string) => {
    if (route.endsWith("/local-recovery-trial")) return {
      available: true, model_available: false, allowed_scenarios: ["DEMO_F1"],
      trial: { trial_id: "f1-failed", scenario: "DEMO_F1", status: "failed",
        incident_id: "inc_f1", series: [], release_reason: "failed", latency_verified: true },
    };
    if (route === "/admin/incidents/inc_f1") return {
      incident_id: "inc_f1", final_mode: "normal_recovered", metrics_before: {}, metrics_after: null,
      detection: null, diagnosis: null, recovery_plans: [], recovery_attempts: [],
      agent_runs: [], status_history: [],
    };
    return { items: [] };
  });
  render(<RecoveryMonitoring />);
  await waitFor(() => expect(apiGet).toHaveBeenCalledWith("/admin/incidents/inc_f1", expect.anything()));
  const result = screen.getByRole("region", { name: "복구 결과" });
  expect(await within(result).findByText("실행 오류로 해제")).toBeVisible();
  expect(within(result).queryByText("장애 후 정상화")).not.toBeInTheDocument();
});

it("does not count a stopped A-2-1 validation event as completed recovery", async () => {
  const at = new Date().toISOString();
  const events = ["detected", "diagnosis_recorded", "reserved", "applied", "validated"]
    .map(note => ({ note, at }));
  apiGet.mockImplementation(async (route: string) => route.endsWith("/local-recovery-trial") ? {
    mode: "worker", available: true, model_available: false, supported_scenarios: ["DEMO_A1"],
    trial: {
      trial_id: "a2-stopped", scenario: "DEMO_A1", status: "stopped",
      incident_id: "inc_stopped", released_at: at, release_reason: "manual",
      incident_detail: {
        incident_id: "inc_stopped", final_mode: "unresolved", detected_at: at, closed_at: at,
        metrics_before: { early_warning: { at } }, metrics_after: null,
        detection: null, diagnosis: null, recovery_plans: [], recovery_attempts: [],
        agent_runs: [], status_history: events,
      },
      series: [],
    },
  } : { items: [] });
  render(<RecoveryMonitoring />);
  const steps = screen.getByRole("region", { name: "실시간 Agent 협업 흐름" });
  expect(await within(steps).findByText("5 / 6 단계 기록")).toBeVisible();
  expect(within(steps).queryByText("6 / 6 단계 기록")).not.toBeInTheDocument();
  expect(screen.getByText("재검증 기록 · 복구 효과 미확인")).toBeVisible();
  expect(screen.getByText("마지막 완료 단계는 복구 실행입니다.")).toBeVisible();
  expect(within(screen.getByRole("region", { name: "복구 결과" }))
    .getByText("강제 중단으로 해제")).toBeVisible();
});

it("keeps the normal traffic control available when the local API returns an allowlist", async () => {
  apiGet.mockImplementation(async (route: string) => route.endsWith("/local-recovery-trial")
    ? { available: true, allowed_scenarios: ["A1", "DEMO_F1"], trial: null }
    : { items: [] });
  render(<RecoveryMonitoring />);
  expect(await screen.findByRole("button", { name: "정상 시험 요청 시작" })).toBeVisible();
});

it.each([
  { status: "completed", releaseReason: "completed", verified: true, expected: "6 / 6 단계 완료" },
  { status: "completed", releaseReason: "completed", verified: false, expected: "5 / 6 단계 기록" },
  { status: "stopped", releaseReason: "manual", verified: true, expected: "4 / 6 단계 기록" },
])("counts the unrecorded F-1 warning only after verified completion ($status, $verified)", async ({
  status, releaseReason, verified, expected,
}) => {
  const at = new Date().toISOString();
  apiGet.mockImplementation(async (route: string) => route.endsWith("/local-recovery-trial") ? {
    mode: "worker", available: true, model_available: false, supported_scenarios: ["DEMO_F1"],
    trial: {
      trial_id: "f1-result", scenario: "DEMO_F1", status, release_reason: releaseReason, released_at: at,
      latency_verified: verified, series: [],
      latency_events: ["detected", "diagnosis_recorded", "reserved", "applied", "validated"].map(note => ({ note, at })),
    },
  } : { items: [] });
  render(<RecoveryMonitoring />);
  const steps = screen.getByRole("region", { name: "실시간 Agent 협업 흐름" });
  expect(await within(steps).findByText(expected)).toBeVisible();
  if (expected.startsWith("6")) {
    expect(within(steps).getByText("별도 조짐 기록 없음")).toBeVisible();
  } else {
    expect(within(steps).queryByText("별도 조짐 기록 없음")).not.toBeInTheDocument();
  }
});
