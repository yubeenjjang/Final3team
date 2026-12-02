import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetAuthStateForTest, setAuthSession } from "@/lib/api/auth";
import {
  markMockDataDetected,
  resetMockDataDetected,
} from "@/lib/api/client";
import { AppShell } from "./AppShell";
import { ComingSoon } from "./ComingSoon";

let mockPathname = "/";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ replace: vi.fn() }),
}));

describe("F3 AppShell & F5 MockBadge", () => {
  beforeEach(() => {
    mockPathname = "/";
    resetAuthStateForTest();
    resetMockDataDetected();
  });

  it("links the header logo to the home page", () => {
    mockPathname = "/festivals/fst_000001";
    render(
      <AppShell>
        <div>축제 상세</div>
      </AppShell>,
    );

    expect(screen.getByRole("link", { name: "놀다가 홈" })).toHaveAttribute("href", "/");
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("F3 renders 5 bottom tabs and applies light theme across routes", () => {
    mockPathname = "/";
    const { rerender } = render(
      <AppShell>
        <div>홈 본문</div>
      </AppShell>,
    );

    const shell = screen.getByTestId("app-shell");
    expect(shell).toHaveAttribute("data-theme", "light");
    expect(shell.className).toContain("bg-canvas");
    expect(screen.getByAltText("NOLDAGA")).toBeInTheDocument();

    const tabs = [
      { label: "홈", href: "/" },
      { label: "축제", href: "/festivals" },
      { label: "동행", href: "/companions" },
      { label: "귀가", href: "/routes/return" },
      { label: "지도", href: "/map" },
    ];

    for (const tab of tabs) {
      const link = screen.getByRole("link", { name: tab.label });
      expect(link).toHaveAttribute("href", tab.href);
    }

    const activeHomeTab = screen.getByRole("link", { name: "홈" });
    expect(activeHomeTab).toHaveAttribute("aria-current", "page");
    expect(activeHomeTab.className).toContain("bg-brand");

    mockPathname = "/companions";
    rerender(
      <AppShell>
        <ComingSoon title="동행 찾기" />
      </AppShell>,
    );

    expect(screen.getByTestId("app-shell")).toHaveAttribute(
      "data-theme",
      "light",
    );
    expect(screen.getByTestId("app-shell").className).toContain("bg-canvas");
    expect(screen.getByRole("link", { name: "동행" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByText("준비 중이에요")).toBeInTheDocument();
  });

  it.each(["놀", "👩🏽‍💻", "𠮷"])("F3 shows login when logged out and preserves %s as the nickname initial", (initial) => {
    render(
      <AppShell>
        <div>본문</div>
      </AppShell>,
    );

    expect(screen.getByRole("link", { name: "로그인" })).toHaveAttribute(
      "href",
      "/auth/login",
    );

    act(() => {
      setAuthSession({
        accessToken: "token-a",
        refreshToken: "token-r",
        user: { userId: "usr_1", displayName: `${initial}다가유저` },
      });
    });

    const accountMenu = screen.getByRole("button", { name: /계정 메뉴/ });
    expect(accountMenu).toHaveTextContent(initial);
    fireEvent.click(accountMenu);
    const accountLink = screen.getByRole("link", { name: /마이페이지/ });
    expect(accountLink).toHaveAttribute("href", "/me");
    expect(screen.getByRole("button", { name: "로그아웃" })).toBeInTheDocument();
  });

  it("shows the total unread message count on the header chat icon", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({
          items: [
            { room_id: "room-1", unread_count: 7, my_status: "joined" },
            { room_id: "room-2", unread_count: 5, my_status: "joined" },
            { room_id: "room-3", unread_count: 9, my_status: "invited" },
          ],
        }),
      ),
    );
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "usr_1", displayName: "테스터" },
    });

    render(
      <AppShell>
        <div>본문</div>
      </AppShell>,
    );

    expect(
      await screen.findByRole("link", {
        name: "채팅, 안 읽은 메시지 12개",
      }),
    ).toHaveTextContent("12");
  });

  it("F5 displays mock badge once mock response is observed", () => {
    render(
      <AppShell>
        <div>본문</div>
      </AppShell>,
    );

    expect(screen.queryByText("모의 데이터")).not.toBeInTheDocument();

    act(() => {
      markMockDataDetected();
    });

    expect(screen.getByText("모의 데이터")).toBeInTheDocument();
  });
});
