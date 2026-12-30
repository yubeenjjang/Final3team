import "@testing-library/jest-dom/vitest";
import { StrictMode } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetAuthStateForTest, setAuthSession } from "@/lib/api/auth";
import { FavoriteListSection } from "./FavoriteListSection";

describe("FavoriteListSection", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    resetAuthStateForTest();
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "user-1", displayName: "테스터" },
    });
  });

  afterEach(() => {
    cleanup();
    resetAuthStateForTest();
    globalThis.fetch = originalFetch;
  });

  it("shows saved festivals in StrictMode instead of treating the cancelled first request as a failure", async () => {
    globalThis.fetch = vi.fn(async () =>
      Response.json({
        total: 1,
        page: 1,
        page_size: 100,
        items: [{ festival_id: "fst_1", name: "찜한 등불축제", thumbnail_url: null, saved_at: "2026-11-26T10:00:00+09:00" }],
      }),
    ) as unknown as typeof fetch;

    render(
      <StrictMode>
        <FavoriteListSection />
      </StrictMode>,
    );

    expect(await screen.findByText("찜한 등불축제")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /전체보기/ })).toHaveAttribute(
      "href",
      "/festivals/favorites",
    );
    expect(screen.queryByRole("button", { name: /다시 불러오기/ })).not.toBeInTheDocument();
  });

  it("shows the original festival image and falls back to the thumbnail and placeholder", async () => {
    globalThis.fetch = vi.fn(async () =>
      Response.json({
        items: [{
          festival_id: "fst_1", name: "찜한 등불축제", image_url: "/favorite-original.jpg",
          thumbnail_url: "/favorite-thumb.jpg", saved_at: "2026-11-26T10:00:00+09:00",
        }],
      }),
    ) as unknown as typeof fetch;

    render(<FavoriteListSection />);
    const card = await screen.findByRole("link", { name: "찜한 등불축제" });
    const original = card.querySelector("img")!;
    expect(original).toHaveClass("festival-card-image");
    expect(new URL(original.getAttribute("src")!, window.location.href).pathname).toBe("/favorite-original.jpg");
    fireEvent.error(original);
    const thumbnail = card.querySelector("img")!;
    expect(new URL(thumbnail.getAttribute("src")!, window.location.href).pathname).toBe("/favorite-thumb.jpg");
    fireEvent.error(thumbnail);
    expect(card).toHaveTextContent("이미지 준비 중");
  });

  it("still offers a retry when the request really fails", async () => {
    globalThis.fetch = vi.fn(async () => new Response("boom", { status: 500 })) as unknown as typeof fetch;

    render(<FavoriteListSection />);

    expect(await screen.findByRole("button", { name: /다시 불러오기/ })).toBeInTheDocument();
  });
});
