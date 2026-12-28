import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as fallbackMap from "@/components/OpenStreetMap";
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
      if (url.includes("/facilities")) {
        const places = url.includes("accommodation%2Cattraction") || url.includes("accommodation,attraction");
        return Response.json({
          items: places
            ? Array.from({ length: 8 }, (_, index) => ({
                facility_id: `hotel_${index + 1}`,
                category: "accommodation",
                name: index === 0 ? "광장 호텔" : `주변 숙소 ${index + 1}`,
                lat: 37.57 + index * 0.0001,
                lng: 126.97 + index * 0.0001,
                // 거리 구간 선별 뒤에도 8곳이 남도록 세 구간에 후보를 분산한다.
                distance_m: [100, 150, 200, 250, 350, 450, 800, 900][index],
                address: "서울 영등포구 여의도동",
                source: "kakao_local",
              }))
            : [
                {
                  facility_id: "station_1",
                  category: "subway_station",
                  name: "주변 지하철역",
                  lat: 37.57,
                  lng: 126.97,
                  distance_m: 320,
                  address: "서울 종로구 세종대로",
                  source: "seoul_subway_station",
                },
                {
                  facility_id: "bus_1",
                  category: "bus_stop",
                  name: "청계광장 정류소",
                  lat: 37.569,
                  lng: 126.978,
                  distance_m: 80,
                  source: "seoul_bus_stop",
                  ref_code: "01123",
                },
                {
                  facility_id: "bus_1_duplicate",
                  category: "bus_stop",
                  name: "청계광장 버스정류장",
                  lat: 37.56905,
                  lng: 126.97804,
                  distance_m: 84,
                  source: "seoul_bus_stop",
                  ref_code: "01999",
                },
              ],
        });
      }
      if (url.includes("/crowd")) {
        if (url.includes("fst_map_002")) {
          return Response.json({
            status: "unsupported",
            unsupported_reason: "outside_seoul",
            notices: ["서울시 실시간 혼잡 정보 지원 지역이 아니에요."],
            areas: [],
          });
        }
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
              center: { lat: 37.5759, lng: 126.9768 },
              boundary: [[
                { lat: 37.574, lng: 126.975 },
                { lat: 37.578, lng: 126.975 },
                { lat: 37.578, lng: 126.979 },
                { lat: 37.574, lng: 126.979 },
              ]],
            },
            {
              area_code: "area_2",
              area_name: "광화문광장",
              relation_type: "adjacent",
              congest_level: "붐빔",
              congest_color: "red",
              congest_message: "사람이 많아요",
              population_min: 3000,
              population_max: 4000,
              observed_at: "2026-11-26T09:00:00+09:00",
              forecast: [],
              center: { lat: 37.572, lng: 126.976 },
              boundary: [],
            },
            {
              area_code: "area_3",
              area_name: "청계천",
              relation_type: "adjacent",
              congest_level: "여유",
              congest_color: "green",
              congest_message: "이동이 원활해요",
              population_min: 200,
              population_max: 500,
              observed_at: "2026-11-26T09:00:00+09:00",
              forecast: [],
              center: { lat: 37.569, lng: 126.982 },
              boundary: [],
            },
          ],
        });
      }
      const festivalPage = {
        is_mock: true,
        total: 3,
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
            festival_id: "fst_01M835BMB1QD1DFYQEN3GR8FVK",
            name: "청계천의 빛",
            region_code: "SEOUL",
            venue_name: "청계광장 일대",
            lat: 37.5692,
            lng: 126.9776,
            start_date: "2026-12-11",
            end_date: "2026-12-31",
            event_status: "upcoming",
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
    expect(await screen.findByRole("application", { name: "청계천의 빛 지도" })).toBeInTheDocument();
    await screen.findByText("주변 지하철역");
    const crowdButton = await screen.findByRole("button", { name: "현재 혼잡도 보통" });
    fireEvent.click(crowdButton);
    expect(screen.getByLabelText("혼잡도 상세")).toHaveTextContent("축제장 주변");
    expect(screen.getByLabelText("혼잡도 상세")).toHaveTextContent("보통 수준");
    expect(screen.getByLabelText("혼잡도 상세")).toHaveTextContent("1,000~2,000명");
    expect(screen.getByLabelText("주변 혼잡 구역")).toHaveTextContent("광화문광장");
    expect(screen.getByLabelText("주변 혼잡 구역")).toHaveTextContent("붐빔");
    expect(screen.getByLabelText("주변 혼잡 구역")).toHaveTextContent("청계천");
    expect(screen.getByLabelText("주변 혼잡 구역")).toHaveTextContent("여유");
    expect(screen.getByText("혼잡도 보통")).toBeInTheDocument();
    expect(screen.getByLabelText("지도 마커 범례")).toHaveTextContent("약간 붐빔");
    expect(screen.getByLabelText("지도 마커 범례")).toHaveTextContent("축제장");
    expect(screen.getByLabelText("지도 마커 범례")).toHaveTextContent("지하철역");
    await waitFor(() => {
      fireEvent.click(screen.getByTitle("청계천의 빛 축제장"));
      expect(screen.getByLabelText("청계천의 빛 축제 정보")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("청계천의 빛 축제 정보")).toHaveTextContent(
      "2026.12.11 ~ 2026.12.31",
    );
    expect(screen.getByRole("link", { name: "축제 상세보기" })).toHaveAttribute(
      "href",
      "/festivals/fst_01M835BMB1QD1DFYQEN3GR8FVK",
    );
    const busMarker = document.querySelector<HTMLElement>('[title="청계광장 정류소 · 버스정류장"]');
    expect(busMarker?.firstElementChild).toHaveClass("festival-map-marker--centered");
    expect(document.querySelectorAll('[title*="청계광장"][title*="버스정류장"]')).toHaveLength(1);
    fireEvent.click(busMarker!);
    const busDetails = await screen.findByRole("article", { name: "청계광장 정류소 상세 정보" });
    expect(busDetails).toHaveTextContent("정류소 번호 (ARS)01123");
    expect(busDetails.previousElementSibling).toBe(screen.getByRole("button", { name: "청계광장 정류소 지도에서 보기" }));
    fireEvent.change(screen.getByRole("searchbox", { name: "축제명 또는 장소 검색" }), {
      target: { value: "해운대" },
    });
    expect(await screen.findByRole("application", { name: "해운대 빛축제 지도" })).toBeInTheDocument();
    expect(screen.getByText("해운대 빛축제 (부산)")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "현재 혼잡도 서울 외 미지원" })).toBeInTheDocument();
    const searchUrl = fetchMock.mock.calls
      .map(([input]) => new URL(String(input), "http://localhost"))
      .find((url) => url.pathname.endsWith("/festivals") && url.searchParams.has("q"));
    expect(searchUrl?.searchParams.get("q")).toBe("해운대");
    expect(searchUrl?.searchParams.get("status")).toBe("ongoing,upcoming,ended");

    fireEvent.click(screen.getByRole("button", { name: /숙소·관광/ }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /숙소·관광/ })).toHaveAttribute("aria-pressed", "true");
      expect(screen.getByText("광장 호텔")).toBeInTheDocument();
    });
    expect(await screen.findByRole("button", { name: "주변 장소 8곳" })).toBeInTheDocument();
    expect(screen.queryByText("주변 숙소 7")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "주변 시설 2개 더보기" }));
    expect(screen.getByText("주변 숙소 7")).toBeInTheDocument();
    expect(screen.getByText("주변 숙소 8")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "광장 호텔 지도에서 보기" }));
    expect(screen.getByRole("application", { name: "광장 호텔 지도" })).toBeInTheDocument();
    expect(screen.getByLabelText("광장 호텔 상세 정보")).toHaveTextContent("서울 영등포구 여의도동");
    expect(screen.getByLabelText("광장 호텔 상세 정보")).toHaveTextContent("100m · 도보 약 2분");
    expect(screen.getByLabelText("광장 호텔 상세 정보")).toHaveTextContent("카카오 장소 검색");
    const hotelButton = screen.getByRole("button", { name: "광장 호텔 지도에서 보기" });
    expect(hotelButton).toHaveAttribute("aria-expanded", "true");

    const laterButton = screen.getByRole("button", { name: "주변 숙소 7 지도에서 보기" });
    const laterRow = laterButton.closest("li");
    const previousRow = laterRow?.previousElementSibling;
    fireEvent.click(laterButton);
    const laterDetails = screen.getByRole("article", { name: "주변 숙소 7 상세 정보" });
    expect(laterDetails.previousElementSibling).toBe(laterButton);
    expect(laterRow?.previousElementSibling).toBe(previousRow);
    expect(hotelButton).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(laterButton);
    expect(laterDetails).not.toBeInTheDocument();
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
    expect(await screen.findByText("지하철역 등 0곳")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "현재 혼잡도 정보 없음" })).not.toHaveTextContent("확인 중"));
    fireEvent.click(within(screen.getByRole("region", { name: "지도 검색" })).getByRole("button", { name: /지난 겨울 등불축제/ }));
    expect(screen.getByText("지하철역 등 0곳")).toBeInTheDocument();
    expect(screen.queryByText("주변 시설 확인 중")).not.toBeInTheDocument();
    expect(screen.queryByText("혼잡도 확인 중")).not.toBeInTheDocument();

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
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/facilities")) return Response.json({ items: [] });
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
            { facility_id: "toilet_2", category: "toilet", name: "종각역 화장실", lat: 37.57, lng: 126.985, distance_m: 440 },
            { facility_id: "hospital_1", category: "hospital", name: "강북삼성병원", lat: 37.568, lng: 126.968, distance_m: 858 },
          ],
        });
      }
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
    expect(screen.queryByText("운영 중", { exact: true })).not.toBeInTheDocument();
    expect(screen.queryByText("강북삼성병원")).not.toBeInTheDocument();
    const facilityUrl = fetchMock.mock.calls
      .map(([input]) => new URL(String(input), "http://localhost"))
      .find((url) => url.pathname.endsWith("/festivals/fst_map_ended/facilities"));
    expect(facilityUrl?.searchParams.get("categories")).toBe("toilet,parking,hospital,emergency");

    await waitFor(() => expect(screen.getByTitle("종각역 화장실 · 화장실")).toBeInTheDocument());
    const select = screen.getByRole("button", { name: "청계광장 화장실 지도에서 보기" });
    fireEvent.click(select);
    expect(select).toHaveAttribute("aria-expanded", "true");
    await waitFor(() => expect(screen.queryByTitle("종각역 화장실 · 화장실")).not.toBeInTheDocument());
    expect(screen.getByTitle("청계광장 화장실 · 화장실")).toBeInTheDocument();
    expect(screen.getByTitle("지난 겨울 등불축제 축제장")).toBeInTheDocument();
    fireEvent.click(select);
    expect(select).toHaveAttribute("aria-expanded", "false");
    await waitFor(() => expect(screen.getByTitle("종각역 화장실 · 화장실")).toBeInTheDocument());
  });

  it.each(["incident", "empty", "error"] as const)("shows the incident layer state for %s", async (scenario) => {
    const incident = {
      type: "control",
      title: "청계광장 차량 통제",
      lat: 37.569,
      lng: 126.978,
      distance_m: 80,
      start_at: new Date(Date.now() - 60_000).toISOString(),
      end_at: new Date(Date.now() + 60_000).toISOString(),
      source: "seoul_topis",
    };
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/traffic-incidents")) {
        if (scenario === "error") return new Response(null, { status: 503 });
        return Response.json({ status: "ok", is_mock: false, items: scenario === "incident" ? [incident] : [] });
      }
      if (path.endsWith("/facilities") || path.endsWith("/crowd")) {
        return Response.json({ status: "ok", items: [], areas: [] });
      }
      return Response.json({
        items: [{
          festival_id: "fst_map_incidents",
          name: "청계광장 축제",
          region_code: "SEOUL",
          lat: 37.57,
          lng: 126.98,
          event_status: "ongoing",
          start_date: "2026-12-01",
          end_date: "2026-12-31",
        }],
      });
    }) as unknown as typeof fetch;

    render(<FestivalMapView />);
    const toggle = await screen.findByRole("button", { name: "돌발" });
    fireEvent.click(toggle);
    if (scenario === "empty") {
      expect(await screen.findByText(/현재 확인된 돌발상황이 없어요/)).toBeInTheDocument();
      expect(screen.queryByText(/불러오지 못했어요/)).not.toBeInTheDocument();
    } else if (scenario === "error") {
      expect(await screen.findByText(/돌발상황을 불러오지 못했어요/)).toBeInTheDocument();
      expect(screen.queryByText(/현재 확인된 돌발상황이 없어요/)).not.toBeInTheDocument();
    } else {
      const marker = await waitFor(() => {
        const element = screen.getByTitle("통제 · 청계광장 차량 통제");
        expect(element).toBeInTheDocument();
        return element;
      });
      expect(screen.getByRole("heading", { name: "주변 돌발상황 (1건)" })).toBeInTheDocument();
      expect(screen.queryByRole("article", { name: "돌발상황 상세" })).not.toBeInTheDocument();
      fireEvent.click(marker);
      const details = screen.getByRole("article", { name: "돌발상황 상세" });
      expect(details).toHaveTextContent("통제 · 청계광장 차량 통제");
      expect(details).toHaveTextContent("시작");
      expect(details).toHaveTextContent("종료");
      expect(details).toHaveTextContent("서울 TOPIS");
      fireEvent.click(toggle);
      expect(details).not.toBeInTheDocument();
      await waitFor(() => expect(screen.queryByTitle("통제 · 청계광장 차량 통제")).not.toBeInTheDocument());
    }
  });

  it.each(["empty", "error"] as const)("shows road layer feedback for %s", async (scenario) => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/crowd-map") && url.searchParams.get("include_roads") === "true") {
        if (scenario === "error") return new Response(null, { status: 503 });
        return Response.json({ layers: { population: { features: [] }, road_traffic: { status: "ok", features: [] } } });
      }
      if (url.pathname.endsWith("/festivals")) {
        return Response.json({ items: [{
          festival_id: "fst_map_roads", name: "청계광장 축제", region_code: "SEOUL",
          lat: 37.57, lng: 126.98, event_status: "ongoing",
          start_date: "2026-12-01", end_date: "2026-12-31",
        }] });
      }
      return Response.json({ status: "ok", items: [], areas: [] });
    }) as unknown as typeof fetch;

    render(<FestivalMapView />);
    const toggle = await screen.findByRole("button", { name: "도로" });
    fireEvent.click(toggle);
    expect(screen.getByText("도로 소통 정보를 확인하고 있어요.")).toBeInTheDocument();
    const message = await screen.findByText(scenario === "empty"
      ? "표시할 도로 구간이 없어요." : "도로 소통 정보를 불러오지 못했어요.");
    expect(message.closest('[role="status"]')).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(message).not.toBeInTheDocument();
  });

  it("reloads roads after the viewport moves or zooms and only while the layer is enabled", async () => {
    const requests: URL[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/crowd-map") && url.searchParams.get("include_roads") === "true") {
        requests.push(url);
        return Response.json({ layers: { population: { features: [] }, road_traffic: { status: "ok", features: [] } } });
      }
      if (url.pathname.endsWith("/festivals")) {
        return Response.json({ items: [{
          festival_id: "fst_map_roads", name: "청계광장 축제", region_code: "SEOUL",
          lat: 37.57, lng: 126.98, event_status: "ongoing",
          start_date: "2026-12-01", end_date: "2026-12-31",
        }] });
      }
      return Response.json({ status: "ok", items: [], areas: [] });
    }) as unknown as typeof fetch;

    const map = vi.spyOn(fallbackMap, "OpenStreetMap").mockImplementation(({ onViewportChange }) => (
      <>
        <button type="button" onClick={() => onViewportChange?.({ south: 37.54, west: 126.94, north: 37.59, east: 127 })}>지도 이동</button>
        <button type="button" onClick={() => onViewportChange?.({ south: 37.56, west: 126.96, north: 37.58, east: 126.99 })}>지도 확대</button>
      </>
    ));
    try {
      render(<FestivalMapView />);
      const toggle = await screen.findByRole("button", { name: "도로" });
      fireEvent.click(screen.getByRole("button", { name: "지도 이동" }));
      expect(requests).toHaveLength(0);
      fireEvent.click(toggle);
      await waitFor(() => expect(requests).toHaveLength(1));
      expect(Object.fromEntries(requests[0].searchParams)).toMatchObject({
        south: "37.54", west: "126.94", north: "37.59", east: "127", include_population: "false",
      });

      fireEvent.click(screen.getByRole("button", { name: "지도 확대" }));
      await waitFor(() => expect(requests).toHaveLength(2));
      expect(Object.fromEntries(requests[1].searchParams)).toMatchObject({
        south: "37.56", west: "126.96", north: "37.58", east: "126.99",
      });
    } finally {
      cleanup();
      map.mockRestore();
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
});
