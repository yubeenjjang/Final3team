import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { apiGet } from "@/lib/api/client";
import { WorkerTrialHistory } from "./WorkerTrialHistory";

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/api/client")>(),
  apiGet: vi.fn(),
}));

it("shows verified completion and manual stop as separate F-1 records", async () => {
  vi.mocked(apiGet).mockResolvedValueOnce({
    available: true,
    items: [
      { trial_id: "run-2", scenario: "DEMO_A1", incident_id: "inc-a21", status: "stopped", flow: "full", started_at: "2026-12-28T06:45:00Z",
        released_at: "2026-12-28T06:46:00Z", verified: false },
      { trial_id: "run-1", status: "completed", flow: "full", started_at: "2026-12-28T06:44:00Z",
        released_at: "2026-12-28T06:45:00Z", verified: true },
    ],
  });
  render(<WorkerTrialHistory />);

  expect(await screen.findByText("A-2-1. 여러 목적지 귀가 요청 폭주 · 높음 · 강제 중단")).toBeInTheDocument();
  expect(screen.getByText("F-1. DB 응답 지연 · 완주")).toBeInTheDocument();
  expect(screen.getByText("사건 ID inc-a21")).toBeInTheDocument();
  expect(screen.getAllByText("복구 재검증 완료")).toHaveLength(1);
  expect(apiGet).toHaveBeenCalledWith("/admin/operations/local-recovery-trial/history", expect.anything());
});
