import "@testing-library/jest-dom/vitest";
import { StrictMode } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetAuthStateForTest, setAuthSession } from "@/lib/api/auth";
import { RecommendationsView } from "./RecommendationsView";

vi.mock("next/navigation", () => ({
  usePathname: () => "/recommendations",
  useRouter: () => ({ replace: vi.fn() }),
}));

const reasons = ["공식 안내에 '에어바운스'가 있어요", "지하철역에서 103m예요"];

describe("RecommendationsView", () => {
  let result: "ok" | "empty" | "error";

  beforeEach(() => {
    result = "ok";
    resetAuthStateForTest();
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "user-1", displayName: "테스터" },
    });
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/me/festival-preferences")) {
        return Response.json({
          scenarios: ["family_relaxed", "friends_activity", "couple_photo", "pet", "solo"],
          onboarding_status: "completed",
          updated_at: "2026-11-26T10:00:00+09:00",
        });
      }
      if (result === "error") return new Response(null, { status: 500 });
      if (result === "empty") return Response.json({ items: [], total: 0, fallback: "all_festivals" });
      return Response.json({
        total: 1,
        page: 1,
        page_size: 5,
        items: [{
          festival_id: "festival-1",
          name: "추천 축제",
          recommendation_reason: reasons,
          region_code: "SEOUL",
          venue_name: "서울광장",
          start_date: "2026-12-01",
          end_date: "2026-12-05",
          event_status: "upcoming",
          thumbnail_url: null,
          image_credit: null,
          source: "mock",
          last_synced_at: "2026-11-26T10:00:00+09:00",
        }],
      });
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    cleanup();
    resetAuthStateForTest();
    vi.restoreAllMocks();
  });

  it("shows every selected preference and provides drag-only carousel chrome and a home link", async () => {
    render(<RecommendationsView />);

    expect(await screen.findByRole("heading", { name: "취향에 맞는 축제를 찾았어요!" })).toBeInTheDocument();
    for (const label of ["가족과 함께", "친구와 액티비티", "연인과 포토존", "반려견 동반", "혼자 즐기기"]) {
      expect(screen.getByText((content) => content.includes(label))).toBeInTheDocument();
    }
    expect(screen.getByText("추천 축제").closest("div.no-scrollbar")).toBeInTheDocument();
    const detailLink = screen.getByRole("link", { name: /축제 상세보기/ });
    expect(detailLink).toHaveAttribute("href", "/festivals/festival-1");

    const carousel = detailLink.closest("div.no-scrollbar") as HTMLDivElement;
    const setPointerCapture = vi.fn();
    Object.defineProperty(carousel, "setPointerCapture", {
      configurable: true,
      value: setPointerCapture,
    });
    fireEvent.pointerDown(carousel, {
      pointerType: "mouse",
      pointerId: 1,
      button: 0,
      clientX: 200,
    });
    fireEvent.pointerUp(carousel, {
      pointerType: "mouse",
      pointerId: 1,
      clientX: 200,
    });
    expect(setPointerCapture).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: /메인페이지로 가기/ })).toHaveAttribute("href", "/");
  });
  it("shows the festival card without rendering recommendation reasons from the API", async () => {
    render(<RecommendationsView />);

    expect(await screen.findByRole("heading", { name: "추천 축제" })).toBeInTheDocument();
    expect(screen.queryByText("추천 이유")).not.toBeInTheDocument();
    for (const reason of reasons) {
      expect(screen.queryByText(reason)).not.toBeInTheDocument();
    }
  });

  it("shows a distinct empty state when A38 returns no cards", async () => {
    result = "empty";
    render(<RecommendationsView />);

    expect(await screen.findByText("선택한 취향에 맞는 축제가 없어요.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "전체 축제 보기" })).toHaveAttribute("href", "/festivals/all");
    expect(screen.queryByText(/좌우로 넘겨/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "추천 필터" })).not.toBeInTheDocument();
  });

  it("retries A38 after an error and restores the recommendations", async () => {
    result = "error";
    render(<RecommendationsView />);

    expect(await screen.findByRole("alert")).toHaveTextContent("추천 축제를 불러오지 못했어요.");
    expect(screen.queryByText(/좌우로 넘겨/)).not.toBeInTheDocument();
    result = "ok";
    fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));

    expect(await screen.findByRole("heading", { name: "추천 축제" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the loaded recommendations in StrictMode (the cancelled first request does not end loading empty)", async () => {
    render(
      <StrictMode>
        <RecommendationsView />
      </StrictMode>,
    );

    expect(await screen.findByText("추천 축제")).toBeInTheDocument();
  });
});
