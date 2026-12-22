import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FeaturedFestivals } from "./FeaturedFestivals";
import { FestivalExploreView } from "./FestivalExploreView";
vi.mock("@/features/accounts/profile/useFestivalPreferenceStatus", () => ({
  useFestivalPreferenceStatus: () => "completed",
}));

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

describe("A38 and A41 list filters", () => {
  const originalFetch = globalThis.fetch;
  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
  });

  it("combines region and dates for A38 and omits the status buttons", async () => {
    const urls: URL[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      urls.push(url);
      const page = Number(url.searchParams.get("page")) || 1;
      return Response.json({ items: [{ ...SAMPLE_ITEM, festival_id: `fst_page${page}` }], total: 21, page });
    }) as typeof fetch;

    render(<FestivalExploreView mode="list" personalized />);
    expect(screen.queryByRole("group", { name: "축제 상태" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("지역 선택"), { target: { value: "SEOUL" } });
    fireEvent.change(screen.getByLabelText("시작일"), { target: { value: "2026-12-01" } });
    fireEvent.change(screen.getByLabelText("종료일"), { target: { value: "2026-12-31" } });
    fireEvent.click(screen.getByRole("button", { name: "날짜 적용" }));

    const matches = (page: string) => urls.some((url) =>
      url.pathname.endsWith("/festivals/recommended") && url.searchParams.get("region") === "SEOUL" &&
      url.searchParams.get("page") === page && url.searchParams.get("date_from") === "2026-12-01" &&
      url.searchParams.get("date_to") === "2026-12-31" && !url.searchParams.has("status"));
    await waitFor(() => expect(matches("1")).toBe(true));
    fireEvent.click(await screen.findByRole("button", { name: "더 보기" }));
    await waitFor(() => expect(matches("2")).toBe(true));
  });

  it("uses A41 cards in the home carousel, festival tab and recent list", async () => {
    const paths: string[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      paths.push(path);
      const item = path.endsWith("/festivals/recent")
        ? { ...SAMPLE_ITEM, festival_id: "fst_recent1", name: "최근 등록 테스트 축제" }
        : SAMPLE_ITEM;
      return Response.json({ items: [item], total: 1, page: 1, fallback: null });
    }) as typeof fetch;

    const home = render(<FeaturedFestivals title="새로 올라온 축제" recent />);
    expect(await screen.findByText("최근 등록 테스트 축제")).toBeInTheDocument();
    home.unmount();

    const festivals = render(<FestivalExploreView />);
    const carousel = await screen.findByLabelText("새로 올라온 축제 카드 목록");
    expect(within(carousel).getByText("최근 등록 테스트 축제")).toBeInTheDocument();
    festivals.unmount();

    render(<FestivalExploreView mode="list" listTitle="새로 올라온 축제" recent />);
    expect(await screen.findByText("최근 등록 테스트 축제")).toBeInTheDocument();
    expect(paths.filter((path) => path.endsWith("/festivals/recent"))).toHaveLength(3);
  });
});

describe("personal recommendations in the festival tab", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
  });

  it("keeps the personalized section and explains when there are no results", async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      const items = path.endsWith("/festivals") ? [SAMPLE_ITEM] : [];
      return Response.json({ items, total: items.length, page: 1, fallback: null });
    }) as typeof fetch;

    render(<FestivalExploreView />);

    expect(await screen.findByRole("status")).toHaveTextContent("취향에 맞는 축제가 아직 없어요.");
    expect(screen.getByRole("heading", { name: "나만을 위한 축제" })).toBeInTheDocument();
  });

  it("keeps the personalized section and explains recommendation API errors", async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/festivals/recommended")) throw new Error("요청 실패");
      const items = path.endsWith("/festivals") ? [SAMPLE_ITEM] : [];
      return Response.json({ items, total: items.length, page: 1, fallback: null });
    }) as typeof fetch;

    render(<FestivalExploreView />);

    expect(await screen.findByRole("alert")).toHaveTextContent("맞춤 추천을 불러오지 못했어요.");
    expect(screen.getByRole("heading", { name: "나만을 위한 축제" })).toBeInTheDocument();
  });
});
