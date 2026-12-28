import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiPost } from "@/lib/api/client";
import { ReportDialog } from "./ReportDialog";

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/api/client")>(),
  apiPost: vi.fn(),
}));

describe("member report dialog", () => {
  beforeEach(() => {
    // jsdom does not implement the native dialog methods.
    HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
    HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.mocked(apiPost).mockReset();
  });

  it("submits a post report with a reason from the shared six-label list", async () => {
    vi.mocked(apiPost).mockResolvedValueOnce({ report_id: "rpt_test01" });
    render(<ReportDialog targetType="companion_post" targetId="pst_test01" onClose={vi.fn()} />);
    const select = screen.getByLabelText("신고 사유");
    expect(Array.from(select.querySelectorAll("option")).slice(1).map(option => option.textContent))
      .toEqual(["스팸", "욕설·비방", "괴롭힘", "사기", "개인정보", "기타"]);
    expect(screen.getByRole("button", { name: "신고 접수" })).toBeDisabled();
    fireEvent.change(select, { target: { value: "fraud" } });
    fireEvent.click(screen.getByRole("button", { name: "신고 접수" }));
    expect(await screen.findByRole("status")).toHaveTextContent("신고가 접수되었습니다.");
    expect(apiPost).toHaveBeenCalledWith("/reports", {
      target_type: "companion_post", target_id: "pst_test01", reason: "fraud",
    }, expect.objectContaining({ signal: expect.any(AbortSignal) }));
  });

  it("shows the duplicate notice for the same reported message", async () => {
    vi.mocked(apiPost).mockRejectedValueOnce(new ApiError({
      status: 409, code: "REPORT_ALREADY_SUBMITTED", message: "중복", requestId: "test", retryable: false,
    }));
    render(<ReportDialog targetType="chat_message" targetId="19" onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("신고 사유"), { target: { value: "abuse" } });
    fireEvent.click(screen.getByRole("button", { name: "신고 접수" }));
    expect(await screen.findByRole("status")).toHaveTextContent("오늘 이미 이 대상을 신고했습니다.");
    expect(apiPost).toHaveBeenCalledWith("/reports", {
      target_type: "chat_message", target_id: "19", reason: "abuse",
    }, expect.anything());
  });
});
