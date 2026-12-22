import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RagDocumentsManagement } from "./RagDocumentsManagement";
import { ReportsManagement } from "./ReportsManagement";
import { AutoHealingDashboard } from "../operations/AutoHealingDashboard";
import { RecoveryMonitoring } from "../operations/RecoveryMonitoring";

const { apiGet, apiPost } = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn() }));
vi.mock("@/lib/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  apiGet, apiPost,
}));

beforeEach(() => {
  apiGet.mockReset();
  apiPost.mockReset();
});

describe("admin management workflows", () => {
  it("uses the authenticated API client defaults for legacy healing runs", async () => {
    apiGet.mockResolvedValue([]);
    apiPost.mockResolvedValue({
      id: "heal_fixture", scenario: "A1", status: "running", started_at: "2026-12-15T00:00:00Z", trace: [],
    });

    render(<AutoHealingDashboard />);
    await waitFor(() => expect(apiGet).toHaveBeenCalledWith("/admin/operations/runs"));
    fireEvent.click(screen.getByRole("button", { name: "시나리오 실행" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/admin/operations/runs", { scenario: "A1" }));
  });

  it("shows only actions allowed for the selected report target and submits the reason", async () => {
    const report = {
      report_id: "rpt_Fixture1", target_type: "companion_post", target_id: "cpo_Fixture1",
      reason: "spam", status: "received", created_at: "2026-12-15T00:00:00Z",
    };
    let status = report.status;
    apiGet.mockImplementation(async (_path: string, options?: { query?: { report_id?: string } }) => {
      const currentReport = { ...report, status };
      if (options?.query?.report_id === report.report_id) {
        return { report: currentReport, room: null, message: null, access_id: null };
      }
      return { items: [currentReport] };
    });
    apiPost.mockImplementation(async () => {
      status = "actioned";
      return { status };
    });

    render(<ReportsManagement />);
    fireEvent.click(await screen.findByRole("button", { name: "상세 보기" }));
    expect(await screen.findByRole("option", { name: "모집글 숨기기" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "계정 정지" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("조치"), { target: { value: "hide_post" } });
    fireEvent.change(screen.getByLabelText("처리 사유"), { target: { value: "신고 내용 확인" } });
    fireEvent.click(screen.getByRole("button", { name: "신고 처리" }));

    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/admin/reports", {
      report_id: report.report_id, action: "hide_post", note: "신고 내용 확인",
    }));
    expect(await screen.findByText(/신고를 조치 완료 처리/)).toBeInTheDocument();
    expect(await screen.findByText("처리 결과")).toBeInTheDocument();
    expect(await screen.findByText(/^조치 완료 ·/)).toBeInTheDocument();
  });

  it("includes the viewed document checksum and reason in a RAG rejection", async () => {
    const item = {
      document_id: "fixture-id", title: "축제 안내 문서", category: "faq", approval_status: "pending",
      chunk_count: 1, checksum: "fixture-checksum", source_url: "https://example.test/guide",
    };
    apiGet.mockResolvedValueOnce({ items: [item], total: 1, page_size: 20 });
    apiGet.mockResolvedValueOnce({ ...item, chunks: [{ chunk_index: 1, preview: "안내 내용" }], events: [] });
    apiGet.mockResolvedValueOnce({ items: [], total: 0, page_size: 20 });
    apiPost.mockResolvedValue({ approval_status: "rejected" });

    render(<RagDocumentsManagement />);
    fireEvent.click(await screen.findByRole("button", { name: "상세 보기" }));
    expect(await screen.findByText("안내 내용")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("판정"), { target: { value: "reject" } });
    expect(screen.getByLabelText("검토 사유")).toBeRequired();
    fireEvent.change(screen.getByLabelText("검토 사유"), { target: { value: "출처 확인 필요" } });
    fireEvent.click(screen.getByRole("button", { name: "검토 결과 저장" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/admin/rag-documents/fixture-id/review", {
      decision: "reject", checksum: "fixture-checksum", reason: "출처 확인 필요",
    }));
  });

  it("loads live metrics and excludes test incidents from active operations", async () => {
    apiGet.mockImplementation(async (path: string) => path === "/admin/route-metrics"
      ? { summary: {}, series: [], to: "2026-12-15T00:00:00Z" }
      : { items: [], total: 0, page_size: 20 });

    render(<RecoveryMonitoring />);
    expect(await screen.findByText("최근 15분 동안 저장된 경로 지표가 없습니다.")).toBeInTheDocument();
    expect(await screen.findByText(/진행 중인 운영 사건이 없습니다/)).toBeInTheDocument();
    expect(apiGet).toHaveBeenCalledWith("/admin/incidents", expect.objectContaining({
      query: { page: 1, active_only: true, test_mode: false },
    }));
  });
});
