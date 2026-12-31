import "@testing-library/jest-dom/vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { dday } from "./dday";
import { FestivalCard } from "./FestivalCard";
import { FestivalExploreView } from "./FestivalExploreView";
import { getRegionLabel, REGION_OPTIONS } from "./regions";

describe("F6 festival explore", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
    window.history.replaceState(null, "", "/");
  });

  it("restores the submitted query and region when returning from detail", async () => {
    window.history.replaceState({ routerState: "kept" }, "", "/festivals/all");
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      Response.json({ items: [], total: 0, page: 1 }));
    globalThis.fetch = fetchMock;

    const list = render(<FestivalExploreView mode="list" />);
    fireEvent.change(screen.getByLabelText("지역 선택"), { target: { value: "SEOUL" } });
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "빛축제" } });
    fireEvent.submit(screen.getByRole("search", { name: "축제 검색" }));
    expect(window.history.state.routerState).toBe("kept");
    list.unmount();

    window.history.pushState(null, "", "/festivals/fst_test001");
    window.history.back();
    await waitFor(() => expect(window.location.pathname).toBe("/festivals/all"));
    fetchMock.mockClear();
    render(<FestivalExploreView mode="list" />);
    expect(screen.getByRole("searchbox")).toHaveValue("빛축제");
    expect(screen.getByLabelText("지역 선택")).toHaveValue("SEOUL");
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const query = new URL(String(fetchMock.mock.calls[0][0]), window.location.href).searchParams;
    expect(query.get("q")).toBe("빛축제");
    expect(query.get("region")).toBe("SEOUL");
  });

  it("shows festival suggestions while typing and keeps only the custom clear control", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      return Response.json({
        items: url.searchParams.get("q") === "서울" ? [{
          festival_id: "fst_seoul",
          name: "서울빛초롱축제",
          region_code: "SEOUL",
          venue_name: "청계천",
          event_status: "ongoing",
        }] : [],
        total: 1,
        page: 1,
      });
    });
    globalThis.fetch = fetchMock;
    render(<FestivalExploreView />);
    const input = screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" });
    fireEvent.change(input, { target: { value: "서울" } });

    const panel = screen.getByRole("region", { name: "축제 검색 추천 목록" });
    expect(within(panel).getByRole("status")).toHaveTextContent("검색 중이에요.");
    const result = await within(panel).findByRole("link", { name: /서울빛초롱축제/ });
    expect(result).toHaveAttribute("href", "/festivals/fst_seoul");
    expect(panel).toHaveTextContent("서울 · 청계천");
    const searchCall = fetchMock.mock.calls.find(([url]) => String(url).includes("q="));
    expect(new URL(String(searchCall?.[0]), "http://localhost").searchParams.get("status"))
      .toBe("ongoing,upcoming,ended");
    expect(input.className).toContain("[&::-webkit-search-cancel-button]:appearance-none");
    expect(screen.getAllByRole("button", { name: "검색어 지우기" })).toHaveLength(1);

    fireEvent.click(result);
    expect(window.history.state.noldagaFestivalExplore).toMatchObject({
      searchInput: "서울", searchQuery: "",
    });
    fireEvent.focus(input);
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "축제 검색 추천 목록" })).not.toBeInTheDocument();
    fireEvent.focus(input);
    expect(screen.getByRole("region", { name: "축제 검색 추천 목록" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "검색어 지우기" }));
    expect(input).toHaveValue("");
    expect(screen.queryByRole("region", { name: "축제 검색 추천 목록" })).not.toBeInTheDocument();
  });

  it("ignores stale suggestion responses and reports empty results and search failures", async () => {
    const stale = Promise.withResolvers<Response>();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const q = new URL(String(input), "http://localhost").searchParams.get("q");
      if (q === "서울") return stale.promise;
      if (q === "실패") throw new Error("mock search failure");
      return Response.json({ items: [], total: 0, page: 1 });
    });
    globalThis.fetch = fetchMock;
    render(<FestivalExploreView />);
    const input = screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" });
    fireEvent.change(input, { target: { value: "서울" } });
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes("q="))).toBe(true));
    fireEvent.change(input, { target: { value: "없는축제" } });
    expect(await screen.findByText("검색 조건에 맞는 축제가 없어요.")).toBeInTheDocument();
    await act(async () => {
      stale.resolve(Response.json({ items: [{ festival_id: "stale", name: "늦은 서울 결과" }], total: 1, page: 1 }));
    });
    expect(screen.queryByText("늦은 서울 결과")).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: "실패" } });
    expect(await screen.findByRole("alert")).toHaveTextContent("검색 중 문제가 생겼어요.");
  });

  it("F6 dday returns D-n before start, 진행 중 during period, 종료 after end, and empty when missing", () => {
    expect(dday("2026-12-05", "2026-12-07", "2026-11-22")).toBe("D-13");
    expect(dday("2026-11-20", "2026-11-25", "2026-11-22")).toBe("진행 중");
    expect(dday("2026-11-22", "2026-11-22", "2026-11-22")).toBe("진행 중");
    expect(dday("2026-11-10", "2026-11-15", "2026-11-22")).toBe("종료");
    expect(dday(null, null, "2026-11-22")).toBe("");
    expect(dday(undefined, "2026-11-30", "2026-11-22")).toBe("");
  });

  it("F6 and F7 switch D-day at Seoul midnight with a UTC clock", () => {
    vi.useFakeTimers();
    try {
      const day = "2026-11-22";
      vi.setSystemTime(new Date("2026-11-21T14:59:59Z"));
      expect(dday(day, day)).toBe("D-1");
      vi.setSystemTime(new Date("2026-11-21T15:00:00Z"));
      expect(dday(day, day)).toBe("진행 중");
    } finally {
      vi.useRealTimers();
    }
  });

  it.each(["filter change", "unmount"])("F6 cancels load more on %s and ignores its late response", async (action) => {
    const item = {
      festival_id: "fst_000001",
      name: "기존 축제",
      region_code: "SEOUL",
      event_status: "ongoing",
    };
    const oldPage = Promise.withResolvers<Response>();
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json({ items: [item], total: 2, page: 1 }))
      .mockReturnValueOnce(oldPage.promise)
      .mockResolvedValueOnce(Response.json({ items: [{ ...item, name: "새 필터 축제" }], total: 1, page: 1 }));
    globalThis.fetch = fetchMock;
    const { unmount } = render(<FestivalExploreView mode="list" />);
    await screen.findAllByText("기존 축제");
    fireEvent.click(screen.getByRole("button", { name: "더 보기" }));

    if (action === "unmount") unmount();
    else {
      fireEvent.change(screen.getByLabelText("지역 선택"), { target: { value: "SEOUL" } });
      await screen.findAllByText("새 필터 축제");
    }
    expect(fetchMock.mock.calls[1][1]?.signal?.aborted).toBe(true);

    await act(async () => {
      oldPage.resolve(Response.json({ items: [{ ...item, festival_id: "old", name: "늦게 도착한 축제" }], total: 10, page: 2 }));
    });
    expect(screen.queryByText("늦게 도착한 축제")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "더 보기" })).not.toBeInTheDocument();
  });

  it("restores filters, loaded pages and scroll position when the list history entry is reopened", async () => {
    window.history.replaceState({
      noldagaFestivalExplore: { region: "SEOUL", status: "", searchQuery: "빛축제" },
    }, "", "/festivals/all");
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    const y = vi.spyOn(window, "scrollY", "get").mockReturnValue(640);
    try {
      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        const page = Number(new URL(String(input), "http://localhost").searchParams.get("page"));
        return Response.json({ items: [{
          festival_id: `fst_page${page}`, name: `${page}페이지 축제`, event_status: "ongoing",
        }], total: 2, page });
      });
      globalThis.fetch = fetchMock;
      const { unmount } = render(<FestivalExploreView mode="list" />);
      await screen.findByText("1페이지 축제");
      fireEvent.click(screen.getByRole("button", { name: "더 보기" }));
      const link = await screen.findByRole("link", { name: /2페이지 축제/ });
      document.addEventListener("click", (event) => event.preventDefault(), { once: true });
      fireEvent.click(link);
      const saved = window.history.state;
      expect(saved.festivalListKey).toBeTruthy();
      unmount();
      window.history.replaceState(saved, "", "/festivals/all");
      render(<FestivalExploreView mode="list" />);
      expect(await screen.findByText("2페이지 축제")).toBeInTheDocument();
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(screen.getByLabelText("지역 선택")).toHaveValue("SEOUL");
      expect(screen.getByRole("searchbox")).toHaveValue("빛축제");
      await waitFor(() => expect(scroll).toHaveBeenCalledWith({ top: 640, behavior: "instant" }));
    } finally {
      y.mockRestore();
      scroll.mockRestore();
      window.history.replaceState(null, "", "/");
    }
  });

  it("F6 maps region codes to Korean labels", () => {
    expect(REGION_OPTIONS).toHaveLength(18);
    expect(getRegionLabel("ALL")).toBe("전체");
    expect(getRegionLabel("SEOUL")).toBe("서울");
    expect(getRegionLabel("BUSAN")).toBe("부산");
    expect(getRegionLabel("JEJU")).toBe("제주");
  });

  it("F6 renders a two-column landscape list with filters and pagination", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      const region = url.searchParams.get("region");
      const status = url.searchParams.get("status");
      const page = Number(url.searchParams.get("page") ?? "1");

      if (region === "SEOUL") {
        return new Response(
          JSON.stringify({
            is_mock: true,
            items: [
              {
                festival_id: "fst_000001",
                name: "한강 축제 테스트",
                region_code: "SEOUL",
                venue_name: "여의도 한강공원",
                lat: 37.528,
                lng: 126.932,
                start_date: "2026-12-05",
                end_date: "2026-12-07",
                event_status: "upcoming",
                thumbnail_url: "https://example.com/thumb1.jpg",
                image_credit: "한국관광공사",
                source: "tourapi",
                last_synced_at: "2026-11-22T00:00:00Z",
              },
              {
                festival_id: "fst_000002",
                name: "도심 야간 축제",
                region_code: "SEOUL",
                venue_name: "광장",
                lat: 37.575,
                lng: 126.976,
                start_date: "2026-11-20",
                end_date: "2026-11-25",
                event_status: "ongoing",
                thumbnail_url: null,
                image_credit: null,
                source: "tourapi",
                last_synced_at: "2026-11-22T00:00:00Z",
              },
            ],
            total: 2,
            page: 1,
            page_size: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (page === 2) {
        return new Response(
          JSON.stringify({
            is_mock: true,
            items: [
              {
                festival_id: "fst_000003",
                name: "추가 축제",
                region_code: "BUSAN",
                venue_name: "해운대",
                lat: 35.158,
                lng: 129.16,
                start_date: "2026-11-21",
                end_date: "2026-11-24",
                event_status: status ?? "ongoing",
                thumbnail_url: null,
                image_credit: null,
                source: "tourapi",
                last_synced_at: "2026-11-22T00:00:00Z",
              },
            ],
            total: 2,
            page: 2,
            page_size: 20,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response(
        JSON.stringify({
          is_mock: true,
          items: [
            {
              festival_id: "fst_000001",
              name: "첫 번째 축제",
              region_code: "SEOUL",
              venue_name: "서울 광장",
              lat: 37.566,
              lng: 126.978,
              start_date: "2026-12-05",
              end_date: "2026-12-07",
              event_status: status ?? "upcoming",
              thumbnail_url: "https://example.com/a.jpg",
              image_credit: "한국관광공사",
              source: "tourapi",
              last_synced_at: "2026-11-22T00:00:00Z",
            },
          ],
          total: 2,
          page: 1,
          page_size: 20,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalExploreView mode="list" listTitle="인기있는 축제" />);

    await waitFor(() => {
      expect(screen.getAllByText("첫 번째 축제").length).toBeGreaterThan(0);
    });
    expect(screen.getByRole("heading", { name: "인기있는 축제" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "나만을 위한 축제" })).not.toBeInTheDocument();
    expect(screen.getByRole("search", { name: "축제 검색" })).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" })).toBeInTheDocument();
    expect(screen.getByLabelText("축제 필터").className).not.toContain("bg-surface-muted");
    expect(screen.getByLabelText("인기있는 축제 목록").querySelector(".grid-cols-2")).not.toBeNull();

    const image = screen.getAllByAltText("첫 번째 축제")[0];
    expect(image).toHaveClass("festival-card-image");
    expect(image.parentElement).toHaveClass("aspect-square");
    expect(screen.getByText("사진 출처: 한국관광공사")).toBeInTheDocument();
    expect(image.parentElement).not.toHaveTextContent("사진 출처");
    const favoriteButton = screen.getAllByRole("button", { name: "찜하기" })[0];
    expect(favoriteButton.className).toContain("bg-transparent");
    expect(favoriteButton.className).not.toContain("rounded-chip");

    fireEvent.click(screen.getByRole("button", { name: "더 보기" }));
    await waitFor(() => {
      expect(screen.getAllByText("추가 축제").length).toBeGreaterThan(0);
    });

    fireEvent.change(screen.getByLabelText("지역 선택"), {
      target: { value: "SEOUL" },
    });
    await waitFor(() => {
      expect(screen.getAllByText("한강 축제 테스트").length).toBeGreaterThan(0);
      expect(screen.getAllByText("도심 야간 축제").length).toBeGreaterThan(0);
    });

    fireEvent.click(screen.getByRole("button", { name: "진행 중" }));
    await waitFor(() => {
      const lastUrl = String(
        fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0],
      );
      expect(lastUrl).toContain("status=ongoing");
    });
  });

  it("searches festivals by name or venue through the q query and shows a two-column result", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      const query = url.searchParams.get("q");
      return Response.json({
        items: query === "빛초롱"
          ? [{
              festival_id: "fst_search01",
              name: "서울빛초롱축제",
              region_code: "SEOUL",
              venue_name: "광화문광장",
              lat: 37.575,
              lng: 126.976,
              start_date: "2026-12-01",
              end_date: "2026-12-14",
              event_status: "upcoming",
              thumbnail_url: null,
              image_credit: null,
              source: "tourapi",
              last_synced_at: "2026-11-26T00:00:00Z",
            }]
          : [],
        total: query === "빛초롱" ? 1 : 0,
        page: 1,
        page_size: 20,
      });
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalExploreView />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());

    fireEvent.change(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" }), {
      target: { value: "빛초롱" },
    });
    fireEvent.click(screen.getByRole("button", { name: "검색" }));

    await screen.findByText("서울빛초롱축제");
    const requestUrl = new URL(String(fetchMock.mock.calls.at(-1)?.[0]), "http://localhost");
    expect(requestUrl.searchParams.get("q")).toBe("빛초롱");
    expect(screen.getByLabelText("축제 검색 결과").querySelector(".grid-cols-2")).not.toBeNull();
  });

  it("F6 prefers the original image and falls back to the thumbnail and then the placeholder", () => {
    render(
      <FestivalCard
        item={{
          festival_id: "fst_000010",
          name: "이미지 실패 테스트 축제",
          region_code: "SEOUL",
          venue_name: "서울 광장",
          lat: 37.566,
          lng: 126.978,
          start_date: "2026-12-05",
          end_date: "2026-12-07",
          event_status: "upcoming",
          image_url: "https://example.com/original.jpg",
          thumbnail_url: "https://example.com/missing.jpg",
          image_credit: "한국관광공사",
          source: "tourapi",
          last_synced_at: "2026-11-22T00:00:00Z",
        }}
        today="2026-11-22"
      />,
    );

    const img = screen.getByAltText("이미지 실패 테스트 축제");
    expect(img).toHaveAttribute("src", "https://example.com/original.jpg");

    fireEvent.error(img);
    const thumbnail = screen.getByAltText("이미지 실패 테스트 축제");
    expect(thumbnail).toHaveAttribute("src", "https://example.com/missing.jpg");
    fireEvent.error(thumbnail);

    expect(screen.getByText("이미지 준비 중")).toBeInTheDocument();
    expect(screen.queryByText(/사진 출처:/)).not.toBeInTheDocument();
    expect(screen.queryByAltText("이미지 실패 테스트 축제")).not.toBeInTheDocument();
  });

});
