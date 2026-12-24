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
