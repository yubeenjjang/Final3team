import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FestivalMapView } from "./FestivalMapView";
import { parseMapSelection } from "./selection";

vi.mock("@/lib/kakao", () => ({ getKakaoJsKey: () => "" }));

describe("FestivalMapView", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
  });

  it("loads located festivals and moves the fallback map when a festival is selected", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/metro-stations")) return Response.json({ is_mock: false, status: "ok", radius_m: 1000,
        stations: url.includes("fst_map_002") ? [] : [{ station_id: "0151", name: "광화문역", line: "5호선", lat: 37.57, lng: 126.97, distance_m: 200,
          crowd: { status: "unavailable", level: null, reason: "no_official_area", area_code: null, area_name: null,
            matched_areas: [], population_min: null, population_max: null, observed_at: null, source: "서울시 실시간 도시데이터" } }] });
      if (url.includes("/traffic-incidents")) {
        return Response.json({
          status: "ok", is_mock: false, observed_at: new Date().toISOString(),
          items: [{ type: "accident", title: "종로 교통사고", lat: 37.57, lng: 126.97,
            distance_m: 320, start_at: new Date(Date.now() - 60_000).toISOString(),
            end_at: new Date(Date.now() + 60_000).toISOString(), source: "seoul_topis" }],
        });
      }
      if (url.includes("/crowd-map")) {
        const busan = url.includes("fst_map_002");
        return Response.json({
          festival_id: busan ? "fst_map_002" : "fst_map_001",
          coverage: { scope: "seoul_only", region_code: busan ? "BUSAN" : "SEOUL", supported: !busan },
          layers: { population: busan
            ? { status: "unsupported", reason: "outside_seoul", features: [] }
            : { status: "ok", features: [{ type: "Feature", geometry: { type: "Polygon", coordinates: [[[126.97, 37.57], [126.98, 37.57], [126.98, 37.58], [126.97, 37.57]]] }, properties: { area_code: "POI009", area_name: "광화문·덕수궁", status: "ok", congest_level: "보통", population_min: 1000, population_max: 2000, observed_at: "2026-11-26T09:00:00+09:00", source: "seoul_citydata" } }] },
            road_traffic: busan ? { status: "unsupported", features: [] } : { status: "ok", features: [{ type: "Feature", geometry: { type: "LineString", coordinates: [[126.97, 37.57], [126.98, 37.57]] }, properties: { link_id: "101", road_name: "종로", congest_level: "서행", speed_kmh: 20, observed_at: "2026-11-26T09:05:00+09:00", time_scope: "road_section", status: "ok", source: "seoul_citydata" } }] },
          },
        });
      }
      if (url.includes("/facilities")) {
        const food = url.includes("food%2Cattraction") || url.includes("food,attraction");
        return Response.json({
          items: [
            {
              facility_id: food ? "food_1" : "station_1",
              category: food ? "food" : "subway_station",
              name: food ? "한강뷰 카페" : "주변 지하철역",
              lat: 37.57,
              lng: 126.97,
              distance_m: 320,
            },
          ],
        });
      }
      if (url.includes("/crowd")) {
        return Response.json({
          status: "ok",
          areas: [
            {
              area_code: "area_1",
              area_name: "축제장 주변",
              relation_type: "contains",
              congest_level: "보통",
              congest_color: "yellow",
              congest_message: "보통 수준",
              population_min: 1000,
              population_max: 2000,
              observed_at: "2026-11-26T09:00:00+09:00",
              forecast: [],
            },
          ],
        });
      }
      const festivalPage = {
        is_mock: true,
        total: 2,
        page: 1,
        page_size: 100,
        items: [
          {
            festival_id: "fst_map_001",
            name: "광화문 겨울빛 축제",
            region_code: "SEOUL",
            venue_name: "광화문광장",
            lat: 37.5759,
            lng: 126.9768,
            start_date: "2026-11-20",
            end_date: "2026-12-31",
            event_status: "ongoing",
            thumbnail_url: null,
            image_credit: null,
            source: "tourapi",
            last_synced_at: "2026-11-26T09:00:00+09:00",
          },
          {
            festival_id: "fst_map_002",
            name: "해운대 빛축제",
            region_code: "BUSAN",
            venue_name: "해운대해수욕장",
            lat: 35.1587,
            lng: 129.1604,
            start_date: "2026-11-25",
            end_date: "2026-12-28",
            event_status: "ongoing",
            thumbnail_url: null,
            image_credit: null,
            source: "tourapi",
            last_synced_at: "2026-11-26T09:00:00+09:00",
          },
        ],
      };
      const q = new URL(url, "http://localhost").searchParams.get("q");
      if (q) {
        return Response.json({
          ...festivalPage,
          items: festivalPage.items.filter((item) => item.name.includes(q)),
        });
      }
      return Response.json(festivalPage);
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalMapView />);

    expect(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /내 위치/ })).not.toBeInTheDocument();
    expect(await screen.findByRole("application", { name: "광화문 겨울빛 축제 지도" })).toBeInTheDocument();
    await screen.findByText("주변 지하철역");
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/crowd-map"))).toBe(false);
    expect(screen.queryByRole("button", { name: "인파 혼잡 켜짐" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "통합 혼잡 지도 보기" }));
    expect(await screen.findByText(/광화문·덕수궁/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText("보통").length).toBeGreaterThan(0));
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/crowd-map") && String(input).includes("include_roads=false"))).toBe(true);
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/crowd") && !String(input).includes("/crowd-map"))).toBe(false);
    expect(screen.getByRole("button", { name: "인파 혼잡 켜짐" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "차량 도로 소통 꺼짐" }));
    expect(screen.getByRole("button", { name: "차량 도로 소통 켜짐" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByText(/주변 도로 1개 링크/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "교통 돌발 꺼짐" }));
    expect(screen.getByRole("button", { name: "교통 돌발 켜짐" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByText("종로 교통사고")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "지하철 꺼짐" }));
    expect(await screen.findByRole("button", { name: /광화문역 5호선/ })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" }), {
      target: { value: "해운대" },
    });
    expect(await screen.findByRole("application", { name: "해운대 빛축제 지도" })).toBeInTheDocument();
    expect(await screen.findByText("서울 외 지역은 인파 지도를 지원하지 않아요.")).toBeInTheDocument();
    expect(screen.getByText("해운대 빛축제 (부산)")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: /광화문역 5호선/ })).not.toBeInTheDocument());
    const searchUrl = fetchMock.mock.calls
      .map(([input]) => new URL(String(input), "http://localhost"))
      .find((url) => url.pathname.endsWith("/festivals") && url.searchParams.has("q"));
    expect(searchUrl?.searchParams.get("q")).toBe("해운대");
    expect(searchUrl?.searchParams.get("status")).toBe("ongoing,upcoming,ended");

    fireEvent.click(screen.getByRole("button", { name: /맛집·관광/ }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /맛집·관광/ })).toHaveAttribute("aria-pressed", "true");
      expect(screen.getByText("한강뷰 카페")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "한강뷰 카페 지도에서 보기" }));
    expect(screen.getByRole("application", { name: "한강뷰 카페 지도" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "한강뷰 카페 지도에서 보기" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("searches festivals outside the default list through A02 q", async () => {
    const located = {
      region_code: "SEOUL",
      venue_name: "청계천",
      start_date: "2025-12-01",
      end_date: "2025-12-31",
      thumbnail_url: null,
      image_credit: null,
      source: "tourapi",
      last_synced_at: "2026-11-26T09:00:00+09:00",
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.includes("/facilities")) return Response.json({ items: [] });
      if (url.pathname.endsWith("/crowd-map")) return Response.json({ layers: { population: { status: "unavailable", features: [] } } });
      if (url.pathname.includes("/crowd")) return Response.json({ status: "ok", areas: [] });
      const q = url.searchParams.get("q");
      const items = q === "없는축제"
        ? []
        : q
        ? [{ ...located, festival_id: "fst_map_ended", name: "지난 겨울 등불축제", lat: 37.57, lng: 126.98, event_status: "ended" }]
        : [{ ...located, festival_id: "fst_map_now", name: "지금 축제", lat: 37.5, lng: 127.0, event_status: "ongoing" }];
      return Response.json({ is_mock: false, total: items.length, page: 1, page_size: 20, items });
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalMapView />);
    expect(await screen.findByRole("application", { name: "지금 축제 지도" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" }), {
      target: { value: "등불" },
    });
    expect(await screen.findByRole("application", { name: "지난 겨울 등불축제 지도" })).toBeInTheDocument();

    fireEvent.change(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" }), {
      target: { value: "없는축제" },
    });
    // 결과가 없으면 지도는 그대로 두고 안내만 보여 준다
    expect(await screen.findByText("검색 조건에 맞는 축제가 없어요.")).toBeInTheDocument();
    expect(screen.getByRole("application", { name: "지난 겨울 등불축제 지도" })).toBeInTheDocument();
  });
  it("shows a search error instead of 'no results' when the search API fails", async () => {
    const located = {
      region_code: "SEOUL",
      venue_name: "청계천",
      start_date: "2026-12-01",
      end_date: "2026-12-31",
      thumbnail_url: null,
      image_credit: null,
      source: "mock",
      last_synced_at: "2026-11-26T09:00:00+09:00",
    };
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input));
      if (url.pathname.endsWith("/facilities")) return Response.json({ items: [] });
      if (url.pathname.endsWith("/crowd-map")) return Response.json({ layers: { population: { status: "unavailable", features: [] } } });
      if (url.pathname.endsWith("/crowd")) return Response.json({ status: "ok", areas: [] });
      if (url.searchParams.get("q")) return new Response("boom", { status: 500 });
      return Response.json({
        is_mock: false,
        total: 1,
        page: 1,
        page_size: 100,
        items: [{ ...located, festival_id: "fst_map_now", name: "지금 축제", lat: 37.5, lng: 127.0, event_status: "ongoing" }],
      });
    }) as unknown as typeof fetch;

    render(<FestivalMapView />);
    expect(await screen.findByRole("application", { name: "지금 축제 지도" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" }), {
      target: { value: "등불" },
    });

    expect(await screen.findByRole("alert")).toHaveTextContent("검색 중 문제가 생겼어요. 잠시 후 다시 시도해 주세요.");
    expect(screen.queryByText("검색 조건에 맞는 축제가 없어요.")).not.toBeInTheDocument();
    expect(screen.getByRole("application", { name: "지금 축제 지도" })).toBeInTheDocument();
  });
  it("opens with the festival and facility category from the detail page link", async () => {
    const base = {
      region_code: "SEOUL",
      venue_name: "청계천",
      start_date: "2025-12-01",
      end_date: "2025-12-31",
      thumbnail_url: null,
      image_credit: null,
      source: "tourapi",
      last_synced_at: "2026-11-26T09:00:00+09:00",
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.includes("/facilities")) {
        return Response.json({
          items: [
            { facility_id: "toilet_1", category: "toilet", name: "청계광장 화장실", lat: 37.569, lng: 126.978, distance_m: 82 },
            { facility_id: "hospital_1", category: "hospital", name: "강북삼성병원", lat: 37.568, lng: 126.968, distance_m: 858 },
          ],
        });
      }
      if (url.pathname.endsWith("/crowd-map")) return Response.json({ layers: { population: { status: "unavailable", features: [] } } });
      if (url.pathname.includes("/crowd")) return Response.json({ status: "ok", areas: [] });
      if (url.pathname.endsWith("/festivals/fst_map_ended")) {
        return Response.json({
          ...base, is_mock: false, festival_id: "fst_map_ended", name: "지난 겨울 등불축제",
          lat: 37.57, lng: 126.98, event_status: "ended", address: null, overview: null,
          fee_text: null, homepage_url: null, image_url: null, image_copyright: null, source_ref: null,
        });
      }
      const items = [{ ...base, festival_id: "fst_map_now", name: "지금 축제", lat: 37.5, lng: 127.0, event_status: "ongoing" }];
      return Response.json({ is_mock: false, total: 1, page: 1, page_size: 100, items });
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<FestivalMapView initialFestivalId="fst_map_ended" initialGroup="safety" initialCategory="toilet" />);

    // 기본 목록에 없는 축제는 A03으로 받아 선택한다
    expect(await screen.findByRole("application", { name: "지난 겨울 등불축제 지도" })).toBeInTheDocument();
    expect(await screen.findByText("청계광장 화장실")).toBeInTheDocument();
    expect(screen.queryByText("강북삼성병원")).not.toBeInTheDocument();
    const facilityUrl = fetchMock.mock.calls
      .map(([input]) => new URL(String(input), "http://localhost"))
      .find((url) => url.pathname.endsWith("/festivals/fst_map_ended/facilities"));
    expect(facilityUrl?.searchParams.get("categories")).toBe("toilet,parking,hospital,emergency");
  });

  it.each([
    ["empty", "현재 표시할 교통 돌발이 없어요."],
    ["mock", "교통 돌발 실데이터가 연결되지 않았어요."],
    ["failure", "교통 돌발 정보를 확인할 수 없어요."],
  ] as const)("shows the correct traffic incident state for %s", async (scenario, message) => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/traffic-incidents")) {
        if (scenario === "failure") return Response.json({ error: { code: "SOURCE_HTTP_ERROR" } }, { status: 503 });
        return Response.json({
          status: "ok", is_mock: scenario === "mock", observed_at: new Date().toISOString(),
          items: scenario === "mock" ? [{ type: "accident", title: "모의 사고", lat: 37.57, lng: 126.98,
            distance_m: 100, start_at: new Date(Date.now() - 1000).toISOString(),
            end_at: new Date(Date.now() + 60000).toISOString(), source: "seoul_topis" }] : [],
        });
      }
      if (url.includes("/facilities")) return Response.json({ items: [] });
      if (url.includes("/crowd-map")) return Response.json({ layers: { population: { status: "unavailable", features: [] } } });
      if (url.includes("/crowd")) return Response.json({ status: "ok", areas: [] });
      return Response.json({ is_mock: false, total: 1, page: 1, page_size: 100, items: [{
        festival_id: "fst_map_001", name: "시험 축제", region_code: "SEOUL", venue_name: "시험 장소",
        lat: 37.57, lng: 126.98, start_date: "2026-12-01", end_date: "2026-12-02", event_status: "ongoing",
        thumbnail_url: null, image_credit: null, source: "tourapi", last_synced_at: null,
      }] });
    }) as unknown as typeof fetch;

    render(<FestivalMapView />);
    fireEvent.click(await screen.findByRole("button", { name: "통합 혼잡 지도 보기" }));
    fireEvent.click(await screen.findByRole("button", { name: "교통 돌발 꺼짐" }));
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText("모의 사고")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "교통 돌발 켜짐" })).toHaveAttribute("aria-pressed", "true");
    if (scenario === "failure") {
      expect(await screen.findByText("서울시 실시간 데이터 조회 실패 · 다시 조회")).toBeInTheDocument();
      const before = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls
        .filter(([url]) => String(url).includes("/crowd-map")).length;
      fireEvent.click(screen.getByRole("button", { name: "실시간 정보 다시 조회" }));
      await waitFor(() => expect((globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls
        .filter(([url]) => String(url).includes("/crowd-map")).length).toBeGreaterThan(before));
    }
  });

  it("ignores invalid map query values", () => {
    expect(parseMapSelection({ festival: "fst_1", group: "safety", category: "hospital" })).toEqual({
      festivalId: "fst_1", group: "safety", category: "hospital",
    });
    expect(parseMapSelection({ group: "nope", category: "toilet" })).toEqual({
      festivalId: null, group: "transport", category: "all",
    });
    expect(parseMapSelection({ festival: "  ", group: "food", category: "toilet" })).toEqual({
      festivalId: null, group: "food", category: "all",
    });
  });

  it("keeps mock metro data grey and removes its legend when switched off", async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/metro-stations")) return Response.json({ is_mock: true, status: "ok", radius_m: 1000,
        stations: [{ station_id: "0150", name: "서울역", line: "1호선", lat: 37.55, lng: 126.97, distance_m: 100,
          crowd: { status: "ok", level: "붐빔", area_code: "POI033", area_name: "서울역",
            matched_areas: [{ area_code: "POI033", area_name: "서울역" }], population_min: 100, population_max: 200,
            observed_at: new Date().toISOString(), source: "서울시 실시간 도시데이터" } }] });
      if (url.includes("/facilities")) return Response.json({ items: [] });
      if (url.includes("/crowd-map")) return Response.json({ layers: { population: { status: "unavailable", features: [] } } });
      if (url.includes("/crowd")) return Response.json({ status: "unavailable", areas: [] });
      return Response.json({ is_mock: false, items: [{ festival_id: "fst_map_001", name: "시험 축제",
        region_code: "SEOUL", lat: 37.55, lng: 126.97, start_date: "2026-12-01", end_date: "2026-12-02",
        event_status: "ongoing", venue_name: "시험 장소" }] });
    }) as unknown as typeof fetch;
    render(<FestivalMapView />);
    fireEvent.click(await screen.findByRole("button", { name: "통합 혼잡 지도 보기" }));
    fireEvent.click(screen.getByRole("button", { name: "지하철 꺼짐" }));
    fireEvent.click(await screen.findByRole("button", { name: /서울역 1호선/ }));
    expect(await screen.findByText(/모의 데이터라 실시간 혼잡 등급을 표시하지 않아요/)).toBeInTheDocument();
    expect(screen.getByLabelText("지하철역 주변 인파 혼잡도 범례")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "지하철 켜짐" }));
    expect(screen.queryByLabelText("지하철역 주변 인파 혼잡도 범례")).not.toBeInTheDocument();
  });

  it("shows separate readings and the outside-radius label for multiple official areas", async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/metro-stations")) return Response.json({ is_mock: false, status: "ok", radius_m: 1000,
        stations: [{ station_id: "0204", name: "을지로4가", line: "2호선", lat: 37.566595, lng: 126.997817,
          distance_m: 829, crowd: { status: "multiple", level: null, reason: "competing_areas",
            area_code: null, area_name: null, area_distance_m: 249.9, matched_areas: [],
            areas: [
              { area_code: "POI060", area_name: "광장(전통)시장", distance_m: 249.9, within_radius: true,
                status: "ok", reason: null, level: "여유", population_min: 4000, population_max: 4500,
                observed_at: new Date().toISOString() },
              { area_code: "POI006", area_name: "종로·청계 관광특구", distance_m: 252.7, within_radius: false,
                status: "ok", reason: null, level: "보통", population_min: 36000, population_max: 38000,
                observed_at: new Date().toISOString() },
            ], population_min: null, population_max: null, observed_at: null } }] });
      if (url.includes("/facilities")) return Response.json({ items: [] });
      if (url.includes("/crowd-map")) return Response.json({ layers: { population: { status: "unavailable", features: [] } } });
      if (url.includes("/crowd")) return Response.json({ status: "unavailable", areas: [] });
      return Response.json({ is_mock: false, items: [{ festival_id: "fst_map_001", name: "시험 축제",
        region_code: "SEOUL", lat: 37.566595, lng: 126.997817, start_date: "2026-12-01", end_date: "2026-12-02",
        event_status: "ongoing", venue_name: "시험 장소" }] });
    }) as unknown as typeof fetch;
    render(<FestivalMapView />);
    fireEvent.click(await screen.findByRole("button", { name: "통합 혼잡 지도 보기" }));
    fireEvent.click(screen.getByRole("button", { name: "지하철 꺼짐" }));
    fireEvent.click(await screen.findByRole("button", { name: /을지로4가 2호선/ }));
    const detail = screen.getByLabelText("선택한 지하철역 상세");
    expect(detail).toHaveTextContent("광장(전통)시장 (POI060) · 역에서 폴리곤까지 249.9m");
    expect(detail).toHaveTextContent("종로·청계 관광특구 (POI006) · 역에서 폴리곤까지 252.7m");
    expect(detail).toHaveTextContent("250m 반경 밖의 경쟁 후보");
    expect(detail).toHaveTextContent("공식 혼잡 등급: 여유");
    expect(detail).toHaveTextContent("공식 혼잡 등급: 보통");
    expect(screen.getByLabelText("지하철역 주변 인파 혼잡도 범례")).toHaveTextContent("복수 관측 구역");
  });
});
