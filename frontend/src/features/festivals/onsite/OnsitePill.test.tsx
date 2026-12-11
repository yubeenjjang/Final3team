import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { getMyOnsiteFestivals, type OnsiteFestival } from "./api";
import { OnsitePill, onsiteReasonText } from "./OnsitePill";

vi.mock("./api", () => ({ getMyOnsiteFestivals: vi.fn() }));
vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

const A: OnsiteFestival = { festival_id: "fst_000001", name: "광안리 축제", reasons: ["bingo", "favorite"], bingo_done: 4 };
const B: OnsiteFestival = { festival_id: "fst_000003", name: "다른 축제", reasons: ["companion"], meet_at: "2026-12-11T10:00:00Z" };

describe("앱 머리 ● 현장 알약", () => {
  afterEach(() => vi.mocked(getMyOnsiteFestivals).mockReset());

  it("진행 중인 내 축제가 없으면 아무것도 그리지 않는다", async () => {
    vi.mocked(getMyOnsiteFestivals).mockResolvedValue({ items: [] });
    const { container } = render(<OnsitePill userId="u1" />);
    await waitFor(() => expect(getMyOnsiteFestivals).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("하나면 그 축제의 현장 모드로 바로 간다", async () => {
    vi.mocked(getMyOnsiteFestivals).mockResolvedValue({ items: [A] });
    render(<OnsitePill userId="u1" />);
    const pill = await screen.findByRole("link", { name: "현장 모드: 광안리 축제" });
    expect(pill).toHaveAttribute("href", "/festivals/fst_000001/live");
    expect(pill).toHaveTextContent("현장");
  });

  it("둘 이상이면 고르기 창을 열고, 왜 떴는지 함께 보여 준다", async () => {
    vi.mocked(getMyOnsiteFestivals).mockResolvedValue({ items: [A, B] });
    render(<OnsitePill userId="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: /진행 중인 내 축제 2곳/ }));
    const dialog = screen.getByRole("dialog", { name: "어느 축제에 계세요?" });
    expect(dialog).toHaveTextContent("빙고 진행 중 · 4/9칸 · 찜한 축제");
    expect(dialog).toHaveTextContent("오늘 동행 약속 19:00");
    expect(screen.getByRole("link", { name: /오늘 동행 약속/ })).toHaveAttribute("href", "/festivals/fst_000003/live");
    fireEvent.click(screen.getByRole("button", { name: "닫기" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("불러오기에 실패하면 조용히 숨는다", async () => {
    vi.mocked(getMyOnsiteFestivals).mockRejectedValue(new Error("network"));
    const { container } = render(<OnsitePill userId="u1" />);
    await waitFor(() => expect(getMyOnsiteFestivals).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("이유 문구는 찜만 있을 때 '찜한 축제'", () => {
    expect(onsiteReasonText({ festival_id: "x", name: "x", reasons: ["favorite"] })).toBe("찜한 축제");
  });
});
