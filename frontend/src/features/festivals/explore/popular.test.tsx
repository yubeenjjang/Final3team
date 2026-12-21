import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FeaturedFestivals } from "./FeaturedFestivals";
import { FestivalExploreView } from "./FestivalExploreView";

const SAMPLE_ITEM = {
  festival_id: "fst_000001",
  name: "서울빛초롱축제",
  region_code: "SEOUL",
  venue_name: "청계천",
  lat: 37.57,
  lng: 126.97,
  start_date: "2026-12-01",
  end_date: "2026-12-31",
  event_status: "ongoing",
  thumbnail_url: null,
  image_url: null,
  image_credit: null,
  source: "tourapi",
  last_synced_at: "2026-12-08T00:00:00+09:00",
  views_7d: 5,
  favorites_7d: 2,
};

describe("A39 popular fallback UI", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
  });

  it("FeaturedFestivals calls /festivals/popular and shows recent fallback badge when fallback is recent", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      Response.json({
        items: [SAMPLE_ITEM],
        window: "7d",
        total: 1,
        page: 1,
        page_size: 4,
        fallback: "recent",
      }),
    );
    globalThis.fetch = fetchMock;

    render(<FeaturedFestivals popular />);

    expect(await screen.findByText("최근 등록순")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/festivals/popular"))).toBe(true);
  });

  it("FeaturedFestivals hides recent fallback badge when fallback is null", async () => {
    const fetchMock = vi.fn(async () =>
      Response.json({
        items: [SAMPLE_ITEM],
        window: "7d",
        total: 1,
        page: 1,
        page_size: 4,
        fallback: null,
      }),
    );
    globalThis.fetch = fetchMock;

    render(<FeaturedFestivals popular />);

    await waitFor(() => expect(screen.getByText("서울빛초롱축제")).toBeInTheDocument());
    expect(screen.queryByText("최근 등록순")).not.toBeInTheDocument();
  });

  it("FestivalExploreView list mode shows recent fallback subtitle for popular section", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      Response.json({
        items: [SAMPLE_ITEM],
        window: "7d",
        total: 1,
        page: 1,
        page_size: 20,
        fallback: "recent",
      }),
    );
    globalThis.fetch = fetchMock;

    render(<FestivalExploreView mode="list" listTitle="인기 축제·행사" popular />);

    expect(await screen.findByText("참여 지표가 모여 최근 등록순으로 보여드려요.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/festivals/popular"))).toBe(true);
  });
});
