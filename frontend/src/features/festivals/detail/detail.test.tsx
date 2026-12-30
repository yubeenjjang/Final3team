import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetAuthStateForTest } from "@/lib/api/auth";
import { FestivalDetailView } from "./FestivalDetailView";

const pushMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: pushMock,
  }),
}));

function buildDetailResponse(overrides: Record<string, unknown> = {}) {
  return {
    is_mock: true,
    festival_id: "fst_000001",
    name: "테스트 문화 축제",
    region_code: "SEOUL",
    venue_name: "테스트 광장",
    lat: 37.5759,
    lng: 126.9768,
    start_date: "2026-12-05",
    end_date: "2026-12-07",
    event_status: "upcoming",
    thumbnail_url: "https://example.com/thumb.jpg",
    image_url: "https://example.com/hero.jpg",
    image_credit: "한국관광공사",
    image_copyright: {
      type: "Type1",
      credit: "한국관광공사",
      modify_allowed: true,
    },
    source: "tourapi",
    source_ref: "tour_1",
    last_synced_at: "2026-11-22T00:00:00Z",
    address: "서울특별시 종로구 테스트로 1",
    overview: "테스트 한 줄 소개입니다.",
    fee_text: "무료",
    homepage_url: "https://example.com",
    ...overrides,
  };
}

describe("F7 festival detail", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    pushMock.mockReset();
    resetAuthStateForTest();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
  });

  it.each([
    ["unavailable", "지금은 주변 시설 정보를 불러올 수 없어요."],
    ["unverified", "아직 주변 화장실 정보를 확인하지 못했어요."],
    ["ok", "주변 화장실 정보가 없어요."],
  ])("shows the correct empty facility message for %s", async (status, message) => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/festivals/fst_000001")) return Response.json(buildDetailResponse());
      if (url.includes("/facilities")) {
        return Response.json({ items: [], status: "ok", categories_status: { toilet: status } });
      }
      return Response.json({ items: [], areas: [] });
    }) as typeof fetch;

    render(<FestivalDetailView festivalId="fst_000001" />);
    fireEvent.click(await screen.findByRole("button", { name: "주변 화장실 정보 보기" }));
    expect(await screen.findByText(message)).toBeInTheDocument();
  });

  it("진행 중일 때만 현장 모드 입구를 보여 주고, #nearby로 오면 화장실까지 내려간다", async () => {
    let status = "ongoing";
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) =>
      String(input).endsWith("/festivals/fst_000001")
        ? Response.json(buildDetailResponse({ event_status: status }))
        : Response.json({ items: [], areas: [] })) as typeof fetch;
    const scrolled: string[] = [];
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function scroll(this: Element) { scrolled.push(this.id); };
    window.history.replaceState(null, "", "#nearby");
    try {
      const { unmount } = render(<FestivalDetailView festivalId="fst_000001" />);
      expect(await screen.findByRole("link", { name: /현장 모드/ })).toHaveAttribute("href", "/festivals/fst_000001/live");
      expect(screen.getByRole("button", { name: "주변 화장실 정보 보기" })).toHaveAttribute("aria-pressed", "true");
      expect(scrolled).toContain("nearby");
      unmount();

      window.history.replaceState(null, "", window.location.pathname);
      scrolled.length = 0;
      status = "upcoming";
      render(<FestivalDetailView festivalId="fst_000001" />);
      expect(await screen.findByRole("button", { name: "주변 화장실 정보 보기" })).toHaveAttribute("aria-pressed", "false");
      expect(screen.queryByRole("link", { name: /현장 모드/ })).toBeNull();
      expect(scrolled).toEqual([]);
    } finally {
      Element.prototype.scrollIntoView = original;
      window.history.replaceState(null, "", window.location.pathname);
    }
  });

  it("F7 renders a landscape detail image, chips, nearby icons, map fallback, and return route banner", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/festivals/fst_000001")) {
        return new Response(JSON.stringify(buildDetailResponse()), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/festivals/fst_000001/companion-posts")) {
        return Response.json({
          items: [
            {
              post_id: "cpo_detail_1",
              author_display_name: "동행친구",
              meet_at: "2026-12-06T09:00:00Z",
              capacity: 4,
              approved_count: 2,
              age_pref: "any",
              gender_pref: "any",
              memo: "테스트 축제 같이 가요!",
              status: "open",
            },
          ],
        });
      }
      if (url.endsWith("/crowd")) {
        return new Response(
          JSON.stringify({
            is_mock: true,
            festival_id: "fst_000001",
            status: "ok",
            coverage: { scope: "seoul_only", region_code: "SEOUL", supported: true },
            source: "seoul_citydata",
            areas: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/weather")) {
        return new Response(
          JSON.stringify({
            is_mock: true,
            festival_id: "fst_000001",
            status: "ok",
            coverage: { scope: "national", region_code: "SEOUL", supported: true },
            source: "kma",
            data: {
              observed_at: "2026-11-22T14:00:00+09:00",
              temperature_c: 6,
              precipitation_mm: 0,
              precipitation_type: "none",
              grid: { nx: 60, ny: 127 },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/festivals/fst_000001/facilities")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                facility_id: "hotel_1",
                category: "accommodation",
                name: "테스트 숙소",
                lat: 37.5762,
                lng: 126.9771,
                distance_m: 240,
                address: "서울특별시 종로구 세종대로 2",
                source: "kakao_local",
              },
              ...[560, 480, 320, 160].map((distance) => ({
                facility_id: `hotel_${distance}`,
                category: "accommodation",
                name: `숙소 ${distance}m`,
                lat: 37.5762,
                lng: 126.9771,
                distance_m: distance,
                source: "kakao_local",
              })),
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          is_mock: true,
          festival_id: "fst_000001",
          status: "ok",
          coverage: { scope: "seoul_only", region_code: "SEOUL", supported: true },
          source: "operator",
          items: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalDetailView festivalId="fst_000001" />);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "테스트 문화 축제" }),
      ).toBeInTheDocument();
    });

    expect(screen.getByRole("region", { name: "축제 정보 갱신" })).toHaveTextContent("2026.11.22 09:00 (한국 시간)");

    const heroImage = screen.getByAltText("테스트 문화 축제");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(heroImage).toHaveClass("festival-card-image");
    expect(screen.getByText("사진 출처: 한국관광공사")).toBeInTheDocument();
    expect(heroImage.parentElement).toHaveClass("aspect-square");
    expect(screen.getByLabelText("썸네일과 기본 정보")).toHaveClass("grid");
    expect(screen.queryByLabelText("축제 목록으로")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("공유하기")).not.toBeInTheDocument();
    expect(screen.getByText("테스트 한 줄 소개입니다.")).toBeInTheDocument();
    expect(screen.getByText("무료")).toBeInTheDocument();
    expect(screen.getByText("서울")).toBeInTheDocument();

    const companionPostLink = await screen.findByRole("link", {
      name: "테스트 축제 같이 가요! 상세보기",
    });
    expect(companionPostLink).toHaveAttribute("href", "/companions/cpo_detail_1");
    expect(screen.getByRole("link", { name: "모집 글쓰기" })).toHaveAttribute(
      "href",
      "/companions?festivalId=fst_000001&write=1",
    );
    expect(screen.getByRole("link", { name: /전체보기/ })).toHaveAttribute(
      "href",
      "/companions?festivalId=fst_000001",
    );

    // 주변 정보는 지도 탭으로 이동하지 않고 상세페이지 안에서 목록·상세를 연다 (A08)
    expect(
      screen.getByRole("link", { name: "지도 탭으로 이동해서 자세히 보기" }),
    ).toHaveAttribute("href", "/map?festival=fst_000001");
    const hotelButton = screen.getByRole("button", { name: "주변 숙소 정보 보기" });
    expect(hotelButton).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(hotelButton);
    expect(hotelButton).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => {
      expect(screen.getByText("테스트 숙소")).toBeInTheDocument();
    });
    const nearbyList = document.getElementById("festival-nearby-list");
    expect(Array.from(nearbyList?.children ?? [], (item) => item.querySelector("strong")?.textContent)).toEqual([
      "숙소 160m", "테스트 숙소", "숙소 320m", "숙소 480m",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "더 보기" }));
    expect(screen.getByRole("button", { name: "숙소 560m 상세 정보 보기" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "접기" }));
    expect(screen.queryByRole("button", { name: "숙소 560m 상세 정보 보기" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "더 보기" }));
    fireEvent.click(screen.getByRole("button", { name: "주변 화장실 정보 보기" }));
    await screen.findByText("주변 화장실 정보가 없어요.");
    expect(screen.queryByRole("button", { name: "더 보기" })).not.toBeInTheDocument();
    fireEvent.click(hotelButton);
    await screen.findByRole("button", { name: "더 보기" });
    expect(screen.queryByRole("button", { name: "숙소 560m 상세 정보 보기" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "테스트 숙소 상세 정보 보기" }));
    expect(screen.getByRole("article", { name: "테스트 숙소 상세 정보" })).toHaveTextContent(
      "서울특별시 종로구 세종대로 2",
    );
    expect(screen.queryByRole("link", { name: /주변 숙소/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/정보는 준비 중이에요/)).not.toBeInTheDocument();

    const returnLink = screen.getByRole("link", { name: /귀가 경로 보기/ });
    expect(returnLink).toHaveAttribute(
      "href",
      "/routes/return?direction=return&festivalId=fst_000001",
    );

    const favoriteButton = screen.getByRole("button", { name: "찜하기" });
    expect(favoriteButton).toHaveClass("bg-transparent");
    expect(favoriteButton).not.toHaveClass("rounded-chip");
  });

  it("F7 shows not found message and link to list on 404", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          error: {
            code: "FESTIVAL_NOT_FOUND",
            message: "축제를 찾을 수 없어요",
            request_id: "req_12345678901234567890123456",
            retryable: false,
          },
        }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      );
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalDetailView festivalId="fst_999999" />);

    await waitFor(() => {
      expect(screen.getByText("축제를 찾을 수 없어요")).toBeInTheDocument();
    });
    expect(screen.getByRole("link", { name: "목록으로" })).toHaveAttribute(
      "href",
      "/festivals",
    );
  });

  it("F7 falls back to placeholder on hero image error and allows period chip wrapping", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/festivals/fst_000001")) {
        return new Response(
          JSON.stringify(
            buildDetailResponse({
              start_date: "2026-11-20",
              end_date: "2026-11-22",
              image_url: "https://example.com/missing-hero.jpg",
            }),
          ),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          is_mock: true,
          festival_id: "fst_000001",
          status: "unsupported",
          coverage: { scope: "seoul_only", region_code: "SEOUL", supported: false },
          source: "seoul_citydata",
          items: [],
          areas: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalDetailView festivalId="fst_000001" />);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "테스트 문화 축제" }),
      ).toBeInTheDocument();
    });

    const periodEl = screen.getByText("2026.11.20 ~ 2026.11.22");
    expect(periodEl.className).not.toContain("truncate");

    const heroImg = screen.getByAltText("테스트 문화 축제");
    expect(screen.queryByText("출처: 한국관광공사")).not.toBeInTheDocument();

    fireEvent.error(heroImg);

    expect(screen.getByText("이미지 준비 중")).toBeInTheDocument();
    expect(screen.queryByText("출처: 한국관광공사")).not.toBeInTheDocument();
    expect(screen.queryByAltText("테스트 문화 축제")).not.toBeInTheDocument();
  });
});
