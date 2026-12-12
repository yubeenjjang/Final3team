import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetMockDataDetected } from "@/lib/api/client";
import { MockBadge } from "@/components/MockBadge";
import { KakaoMap } from "@/components/KakaoMap";
import { ReturnRouteView } from "./ReturnRouteView";
import { storeRouteAccess, type ReadyRoute, type ReturnRouteRequest, type RouteCandidate } from "./api";
import { RETURN_ROUTE_RESET_EVENT } from "./returnRouteNavigation";
import { MAP_PALETTE, SUBWAY_LINE_COLORS } from "@/lib/mapPalette";
import { crowdUnavailableReason, recommendationForRoute } from "./routeComparisonFallback";

vi.mock("@/components/KakaoMap", () => ({ KakaoMap: vi.fn(() => null) }));

const FESTIVAL = {
  festival_id: "fst_000001", name: "광화문 겨울빛 축제", venue_name: "광화문광장", lat: 37.5759, lng: 126.9768, is_mock: true,
};
const DEFAULT_FESTIVAL = {
  festival_id: "fst_01M835BMB1QD1DFYQEN3GR8FVK", name: "청계천의 빛", venue_name: "청계천 청계광장 일대", lat: 37.569, lng: 126.9783,
};
const ACCESS = { id: "rr_route01", token: "rrt_test" };
const QUEUED = {
  route_request_id: ACCESS.id, route_status: "queued", route_access_token: ACCESS.token, retry_after_s: 2, is_mock: true,
};
const NOTICE = "공식 교통통제 반영 여부를 확인하지 못했어요.";
const ROUTE = {
  route_request_id: ACCESS.id,
  route_status: "ready",
  completed_valid_route: true,
  route_preference: "fastest",
  travel_mode: "transit",
  origin: { name: FESTIVAL.venue_name, lat: FESTIVAL.lat, lng: FESTIVAL.lng },
  destination: { label: "서울역" },
  route_candidates: [{
    candidate_id: "c1", summary: "지하철 1회 환승(모의)", duration_min: 38, walk_m: 650, transfers: 1,
    legs: [
      { mode: "walk", duration_min: 6, path: [[37.5759, 126.9768], [37.572, 126.979]] },
      {
        mode: "subway", duration_min: 24, line: "2호선",
        path: [[37.572, 126.979], [37.5641, 126.9839]],
        stops: [
          { id: "s1", name: "시청역", lat: 37.572, lng: 126.979 },
          { id: "s-mid", name: "을지로입구역", lat: 37.568, lng: 126.981 },
          { id: "s2", name: "서울역", lat: 37.5641, lng: 126.9839 },
        ],
      },
    ],
  }],
  route_recommendations: {
    fastest: { status: "available", candidate_id: "c1", reason: "소요 시간이 가장 짧아요." },
    min_walk: { status: "insufficient", candidate_id: null, reason: "도보 거리 정보가 없어요." },
    fewest_transfers: { status: "insufficient", candidate_id: null, reason: "환승 정보가 없어요." },
    less_crowded: { status: "insufficient", candidate_id: null, reason: "혼잡 근거가 없어요." },
    accessible: { status: "insufficient", candidate_id: null, reason: "편의 근거가 없어요." },
  },
  notices: [NOTICE],
  is_mock: true,
} satisfies ReadyRoute & { is_mock: boolean };
const fetchApi = vi.fn<typeof fetch>();
const map = vi.mocked(KakaoMap);

function reply(body: unknown, status = 200) {
  fetchApi.mockResolvedValueOnce(Response.json(body, { status }));
}

async function flush(ms = 0) {
  await act(async () => vi.advanceTimersByTimeAsync(ms));
}

async function openWithFestival() {
  reply(FESTIVAL);
  const rendered = render(<><ReturnRouteView festivalId={FESTIVAL.festival_id} initialDirection="return" /><MockBadge /></>);
  await flush();
  fireEvent.change(screen.getByLabelText("도착지"), { target: { value: "서울역" } });
  return rendered;
}

function findRoute() {
  fireEvent.click(screen.getByRole("button", { name: "집으로 가는 길 찾기" }));
}

function submittedRequest(callIndex: number) {
  return JSON.parse(String(fetchApi.mock.calls[callIndex]?.[1]?.body)) as ReturnRouteRequest;
}

async function openAccessibleRecommendation(candidate: RouteCandidate) {
  storeRouteAccess(ACCESS);
  reply({
    ...ROUTE,
    route_candidates: [candidate],
    route_recommendations: {
      ...ROUTE.route_recommendations,
      accessible: {
        status: "available",
        candidate_id: candidate.candidate_id,
        reason: candidate.accessibility_reason ?? "이동 편의 정보를 비교했어요.",
      },
    },
  });
  render(<ReturnRouteView routeId={ACCESS.id} />);
  await flush();
  return screen.getByRole("button", { name: /이동 편한/ });
}

describe("F8 return route flow", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
    window.sessionStorage.clear();
    vi.useFakeTimers();
    vi.stubGlobal("fetch", fetchApi);
    vi.stubEnv("NEXT_PUBLIC_API_BASE", "http://localhost:8000/api/v1");
    vi.stubEnv("NEXT_PUBLIC_SHOW_MOCK_TOOLS", "0");
    fetchApi.mockReset();
    map.mockClear();
    resetMockDataDetected();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("prefills the festival and renders the 38-minute result after polling", async () => {
    await openWithFestival();
    expect(screen.getByText(FESTIVAL.name)).toBeInTheDocument();
    expect(screen.queryByLabelText("시나리오")).not.toBeInTheDocument();
    expect(screen.queryByText("38분")).not.toBeInTheDocument();
    reply(QUEUED, 202);
    reply({ route_request_id: ACCESS.id, route_status: "processing", retry_after_s: 2 });
    reply(ROUTE);

    findRoute();
    await flush();
    expect(screen.getByText(/아직 확정된 경로가 아니에요/)).toHaveAttribute("role", "status");
    expect(submittedRequest(1)).toMatchObject({
      request_id: expect.stringMatching(/^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/),
      festival_id: FESTIVAL.festival_id,
      origin: { type: "festival" },
      destination: { type: "place", query: "서울역" },
      route_preference: "fastest",
    });
    expect(fetchApi.mock.calls[1][0]).toBe("http://localhost:8000/api/v1/routes/return");
    expect(new Headers(fetchApi.mock.calls[1][1]?.headers).has("X-Mock-Scenario")).toBe(false);

    await flush(4000);

    expect(fetchApi).toHaveBeenCalledTimes(4);
    expect(fetchApi.mock.calls[2][0]).toBe(`http://localhost:8000/api/v1/routes/return/${ACCESS.id}`);
    expect(new Headers(fetchApi.mock.calls[2][1]?.headers).get("X-Route-Access-Token")).toBe(ACCESS.token);
    const card = screen.getByRole("button", { name: /38분/ });
    expect(card.querySelector(".lucide-chevron-right")).not.toBeInTheDocument();
    for (const label of ["추천", "도보 650m", "환승 1회", "지하철 2호선"]) {
      expect(within(card).getByText(label)).toBeInTheDocument();
    }
    expect(screen.getByRole("list", { name: "경로 안내" })).toHaveTextContent(NOTICE);
    expect(screen.getByText("모의 데이터")).toBeInTheDocument();
    expect(map.mock.lastCall?.[0]).toMatchObject({
      styledPolylines: [
        expect.objectContaining({ id: "walk-0", strokeColor: MAP_PALETTE.walk, strokeStyle: "shortdash" }),
        expect.objectContaining({ id: "subway-1", strokeColor: SUBWAY_LINE_COLORS["2"] }),
      ],
      markers: [
        { lat: FESTIVAL.lat, lng: FESTIVAL.lng, title: `출발 · ${FESTIVAL.venue_name}` },
        expect.objectContaining({ lat: 37.572, lng: 126.979, caption: "승차 · 시청역", variant: "route-subway" }),
        expect.objectContaining({ lat: 37.5641, lng: 126.9839, caption: "하차 · 서울역", variant: "route-subway" }),
        { lat: 37.5641, lng: 126.9839, title: "도착 · 서울역" },
      ],
    });

    expect(card).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(card);
    expect(card).toHaveAttribute("aria-expanded", "true");
    const detail = screen.getByTestId("route-detail-c1");
    expect(within(detail).getByRole("list", { name: "지하철 1회 환승(모의) 상세 경로" })).toBeInTheDocument();
    expect(detail).toHaveTextContent("광화문광장에서 시청역까지 걸어서 이동");
    expect(detail).toHaveTextContent("2호선 지하철");
    expect(detail).toHaveTextContent("경유 정류장 1곳");
    expect(detail).toHaveTextContent("을지로입구역");
    expect(detail).toHaveTextContent("승차시청역");
    expect(detail).toHaveTextContent("하차서울역");
  });

  it("selects 청계천의 빛 by default and omits the heart from the heading", async () => {
    reply(DEFAULT_FESTIVAL);
    const { container } = render(<ReturnRouteView />);
    await flush();

    expect(screen.getAllByText(DEFAULT_FESTIVAL.name).length).toBeGreaterThan(0);
    expect(fetchApi.mock.calls[0][0]).toBe(
      `http://localhost:8000/api/v1/festivals/${DEFAULT_FESTIVAL.festival_id}`,
    );
    expect(container.querySelector(".lucide-heart")).not.toBeInTheDocument();
    expect(map.mock.lastCall?.[0]).toMatchObject({
      center: { lat: DEFAULT_FESTIVAL.lat, lng: DEFAULT_FESTIVAL.lng },
    });
  });

  it("starts with a visit and preserves the address and custom return origin when swapping", async () => {
    reply(FESTIVAL);
    render(<ReturnRouteView festivalId={FESTIVAL.festival_id} />);
    await flush();

    expect(screen.getByRole("heading", { name: "축제 즐기러 가기!" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("출발 장소"), { target: { value: "서울역" } });
    fireEvent.click(screen.getByRole("button", { name: "출발지와 도착지 바꾸기" }));
    expect(screen.getByRole("heading", { name: "집으로 가는 길!" })).toBeInTheDocument();
    expect(screen.getByLabelText("도착지")).toHaveValue("서울역");
    fireEvent.change(screen.getByLabelText("귀가 출발지 유형"), { target: { value: "place" } });
    fireEvent.change(screen.getByLabelText("귀가 출발 장소"), { target: { value: "광화문역" } });
    fireEvent.click(screen.getByRole("button", { name: "출발지와 도착지 바꾸기" }));
    expect(screen.getByLabelText("출발 장소")).toHaveValue("서울역");
    fireEvent.click(screen.getByRole("button", { name: "출발지와 도착지 바꾸기" }));
    expect(screen.getByLabelText("귀가 출발 장소")).toHaveValue("광화문역");
    reply(ROUTE);
    findRoute();
    await flush();
    expect(submittedRequest(1).origin).toEqual({ type: "place", query: "광화문역" });
  });

  it("returns to the input screen when the active return tab is selected again", async () => {
    await openWithFestival();
    reply({ ...ROUTE, route_status: "ready" });

    findRoute();
    await flush();
    expect(screen.getByRole("button", { name: /38분/ })).toBeInTheDocument();

    await act(async () => {
      window.dispatchEvent(new Event(RETURN_ROUTE_RESET_EVENT));
    });

    expect(screen.getByRole("button", { name: "축제 가는 길 찾기" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /38분/ })).not.toBeInTheDocument();
  });

  it("searches and selects a festival, submits a custom origin and opens the sync result", async () => {
    vi.stubEnv("NEXT_PUBLIC_SHOW_MOCK_TOOLS", "1");
    reply(DEFAULT_FESTIVAL);
    render(<ReturnRouteView initialDirection="visit" />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: new RegExp(DEFAULT_FESTIVAL.name) }));
    fireEvent.change(screen.getByRole("searchbox", { name: "축제 검색" }), { target: { value: "겨울빛" } });
    reply({ items: [FESTIVAL], total: 1, is_mock: true });
    await flush(250);
    expect(new URL(String(fetchApi.mock.calls[1][0])).searchParams.get("q")).toBe("겨울빛");
    fireEvent.click(screen.getByRole("button", { name: new RegExp(FESTIVAL.name) }));
    fireEvent.change(screen.getByLabelText("출발 장소"), { target: { value: "시청역" } });
    fireEvent.change(screen.getByLabelText("시나리오"), { target: { value: "sync_ready" } });
    reply({ ...ROUTE, route_preference: "min_walk" });

    fireEvent.click(screen.getByRole("button", { name: "축제 가는 길 찾기" }));
    await flush(5000);

    expect(fetchApi).toHaveBeenCalledTimes(3);
    expect(submittedRequest(2)).toMatchObject({
      festival_id: FESTIVAL.festival_id, origin: { type: "place", query: "시청역" },
      destination: { type: "festival" }, route_preference: "fastest",
    });
    expect(fetchApi.mock.calls[2][0]).toBe("http://localhost:8000/api/v1/routes/visit");
    expect(new Headers(fetchApi.mock.calls[2][1]?.headers).get("X-Mock-Scenario")).toBe("sync_ready");
    expect(screen.getByRole("button", { name: /38분/ })).toBeInTheDocument();
  });

  it.each([
    ["async_timeout", "timed_out", "경로를 찾는 시간이 초과됐어요."],
    ["async_unavailable", "unavailable", "경로 정보를 가져오지 못했어요."],
  ])("shows %s and retries with a new request ID", async (scenario, status, message) => {
    vi.stubEnv("NEXT_PUBLIC_SHOW_MOCK_TOOLS", "1");
    await openWithFestival();
    fireEvent.change(screen.getByLabelText("시나리오"), { target: { value: scenario } });
    reply(QUEUED, 202);
    reply({ ...QUEUED, route_status: "processing" });
    reply({ route_status: status, error: { message }, notices: [NOTICE] });

    findRoute();
    await flush(4000);

    expect(new Headers(fetchApi.mock.calls[1][1]?.headers).get("X-Mock-Scenario")).toBe(scenario);
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(screen.getByRole("list", { name: "경로 안내" })).toHaveTextContent(NOTICE);
    expect(screen.getByLabelText("도착지")).toHaveValue("서울역");
    reply(ROUTE);
    fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
    await flush();
    expect(submittedRequest(4).request_id).not.toBe(submittedRequest(1).request_id);
    expect(screen.getByRole("button", { name: /38분/ })).toBeInTheDocument();
  });

  it.each(["unavailable", "timed_out", "rejected"] as const)(
    "does not poll when submission immediately returns %s",
    async (status) => {
      await openWithFestival();
      const message = `${status} 즉시 실패`;
      reply({
        route_request_id: ACCESS.id,
        route_status: status,
        error: { message },
        notices: [NOTICE],
      });

      findRoute();
      await flush();

      expect(fetchApi).toHaveBeenCalledTimes(2);
      expect(fetchApi.mock.calls[1][1]?.method).toBe("POST");
      expect(screen.getByRole("alert")).toHaveTextContent(message);
      expect(screen.getByRole("list", { name: "경로 안내" })).toHaveTextContent(NOTICE);
    },
  );

  it("renders a Kakao result when optional numeric fields are null", async () => {
    await openWithFestival();
    reply({
      ...ROUTE,
      provider: "kakao",
      route_candidates: [{
        ...ROUTE.route_candidates[0],
        duration_min: null,
        walk_m: null,
        transfers: null,
        fare_krw: null,
        legs: [{ mode: "transit", duration_min: null, line: null }],
      }],
    });

    findRoute();
    await flush();

    expect(screen.getByText("도보 정보 없음")).toBeInTheDocument();
    expect(screen.getByText("환승 정보 없음")).toBeInTheDocument();
    const card = screen.getByRole("button", { name: /시간 정보 없음/ });
    expect(card).toHaveTextContent("시간 정보 없음");
    expect(card).toHaveTextContent("대중교통 시간 정보 없음");
  });

  it.each([400, 404, 422, 503])("keeps the inputs and shows the error on HTTP %s", async (status) => {
    await openWithFestival();
    const code = status === 503 ? "ROUTE_OVERLOADED" : "INVALID";
    const message = "입력한 위치를 확인해 주세요.";
    reply({ error: { code, message } }, status);
    findRoute();
    await flush();

    expect(screen.getByRole("alert")).toHaveTextContent(status === 503 ? "요청이 많아요. 잠시 뒤 다시 시도해 주세요" : message);
    expect(screen.getByLabelText("도착지")).toHaveValue("서울역");
    expect(screen.getByText(FESTIVAL.name)).toBeInTheDocument();
  });

  it("shows a retry action after five pending lookups", async () => {
    await openWithFestival();
    reply(QUEUED, 202);
    for (let index = 0; index < 5; index += 1) reply({ ...QUEUED, route_status: "processing" });
    findRoute();
    await flush(20_000);

    expect(fetchApi).toHaveBeenCalledTimes(7);
    expect(screen.getByRole("alert")).toHaveTextContent("지금은 확인할 수 없어요");
    expect(screen.getByRole("button", { name: "다시 시도" })).toBeInTheDocument();
  });

  it("F8 repeats the same direct lookup after five pending responses", async () => {
    storeRouteAccess(ACCESS);
    for (let index = 0; index < 5; index += 1) reply({ ...QUEUED, route_status: "processing" });
    render(<ReturnRouteView routeId={ACCESS.id} />);
    await flush(8000);
    expect(screen.queryByLabelText("도착지")).not.toBeInTheDocument();
    reply(ROUTE);
    fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
    await flush();
    expect(fetchApi.mock.calls).toHaveLength(6);
    expect(fetchApi.mock.lastCall?.[0]).toBe(fetchApi.mock.calls[0][0]);
    expect(fetchApi.mock.lastCall?.[1]?.method).toBe("GET");
    expect(screen.getByRole("button", { name: /38분/ })).toBeInTheDocument();
  });

  it.each(["timed_out", "unavailable"])("F8 opens the form when a direct route ends as %s and shows the error once", async (status) => {
    storeRouteAccess(ACCESS);
    reply({ route_status: status, error: { message: NOTICE }, notices: [NOTICE, "다른 안내"] });
    render(<ReturnRouteView routeId={ACCESS.id} />);
    await flush();
    expect(screen.getAllByText(NOTICE)).toHaveLength(1);
    expect(screen.getByText("다른 안내")).toBeInTheDocument();
    expect(screen.queryByLabelText("도착지")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "새 경로 찾기" }));
    expect(screen.getByLabelText("도착지")).toBeInTheDocument();
    expect(fetchApi).toHaveBeenCalledTimes(1);
  });

  it.each(["submission", "lookup"])("F8 aborts a stalled %s after ten seconds and offers retry", async (step) => {
    if (step === "lookup") {
      storeRouteAccess(ACCESS);
      fetchApi.mockImplementationOnce(() => new Promise(() => {}));
      render(<ReturnRouteView routeId={ACCESS.id} />);
      await flush();
    } else {
      await openWithFestival();
      fetchApi.mockImplementationOnce(() => new Promise(() => {}));
      findRoute();
    }

    const signal = fetchApi.mock.lastCall?.[1]?.signal;
    await flush(10_000);
    expect(signal?.aborted).toBe(true);
    expect(screen.getByRole("alert")).toHaveTextContent("서버 응답 시간이 초과됐어요.");
    expect(screen.getByRole("button", { name: "다시 시도" })).toBeEnabled();
  });

  it("opens an assistant route link with an immediate GET and updates the selected path", async () => {
    const first = ROUTE.route_candidates[0];
    const second = {
      ...first,
      candidate_id: "c2",
      summary: "다른 경로",
      legs: [{ mode: "bus", duration_min: 40, path: [[37.5759, 126.9768], [37.57, 126.98]] }],
    } satisfies (typeof ROUTE)["route_candidates"][number];
    reply({ ...ROUTE, route_candidates: [first, second], route_recommendations: {
      fastest: { status: "available", candidate_id: "c1", reason: "가장 빠름" },
      min_walk: { status: "available", candidate_id: "c2", reason: "도보 최소" },
    } });
    window.history.replaceState(null, "", `/routes/return?${new URLSearchParams(ACCESS)}`);
    render(<ReturnRouteView routeId={ACCESS.id} />);
    await flush();

    expect(fetchApi).toHaveBeenCalledTimes(1);
    expect(window.location.search).toBe(`?id=${ACCESS.id}`);
    const [url, options] = fetchApi.mock.calls[0];
    expect(url).toBe(`http://localhost:8000/api/v1/routes/return/${ACCESS.id}`);
    expect(options?.method).toBe("GET");
    expect(new Headers(options?.headers).get("X-Route-Access-Token")).toBe(ACCESS.token);
    const card = screen.getByRole("button", { name: /도보 최소 · 다른 경로/, pressed: false });
    fireEvent.click(card);
    expect(card).toHaveAttribute("aria-pressed", "true");
    expect(map.mock.lastCall?.[0].styledPolylines).toEqual([
      expect.objectContaining({ id: "bus-0", path: second.legs[0].path, strokeColor: MAP_PALETTE.bus }),
    ]);
  });

  it("shows a recommended route that comes after the first three candidates", async () => {
    const first = ROUTE.route_candidates[0];
    const others = [2, 3, 4, 5].map((n) => ({
      ...first,
      candidate_id: `c${n}`,
      summary: `후보 ${n}`,
    })) satisfies (typeof ROUTE)["route_candidates"];
    reply({ ...ROUTE, route_candidates: [first, ...others], route_recommendations: {
      fastest: { status: "available", candidate_id: "c1", reason: "가장 빠름" },
      accessible: { status: "available", candidate_id: "c5", reason: "엘리베이터 확인" },
    } });
    window.history.replaceState(null, "", `/routes/return?${new URLSearchParams(ACCESS)}`);
    render(<ReturnRouteView routeId={ACCESS.id} />);
    await flush();

    expect(screen.getByRole("button", { name: /이동 편한 · 후보 5/ })).toBeInTheDocument();
  });

  it("shows elevator exits at the matching stations and lines in the accessible route", async () => {
    const unverifiedWalk = "도보 구간의 계단·경사 정보는 확인되지 않았어요.";
    const source = "지하철 승강기 정보 출처: 서울교통공사 승강기 가동현황(공공누리)";
    const card = await openAccessibleRecommendation({
      ...ROUTE.route_candidates[0],
      summary: "충무로에서 잠실까지",
      walk_m: 340,
      accessible_status: "verified",
      accessibility_score: 69,
      accessibility_reason: "이동 편의 정보가 확인된 경로예요 · 환승 1번 · 도보 약 340m · 잠실역 1번 출입구",
      legs: [
        { mode: "subway", duration_min: 4, line: "지하철 4호선", stops: [
          { name: "충무로역" }, { name: "동대문 역사문화공원(DDP)" },
        ] },
        { mode: "subway", duration_min: 22, line: "수도권 2호선", stops: [
          { name: "동대문역사문화공원역" }, { name: "잠실(송파구청)" },
        ] },
      ],
      elevator_status: [
        { station: "충무로", line: "4호선", role: "board", status: "available", exits: ["7번 출입구"] },
        { station: "동대문역사문화공원", line: "4호선", role: "transfer", status: "available", exits: ["4번 출입구"] },
        { station: "동대문역사문화공원", line: "2호선", role: "transfer", status: "available", exits: ["1번 출입구"] },
        { station: "잠실", line: "2호선", role: "alight", status: "available", exits: ["1번 출입구", "6번 출입구"] },
      ],
      unverified_segments: [{ type: "walk_slope_stairs", reason: unverifiedWalk }],
    });

    expect(within(card).getByText("엘리베이터 정보 확인")).toBeInTheDocument();
    expect(screen.getAllByText("엘리베이터 정보 확인")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: /^가장 빠른/ }));
    expect(screen.getByText("엘리베이터 7번 출입구")).toBeInTheDocument();
    expect(screen.queryByText(unverifiedWalk)).not.toBeInTheDocument();
    expect(screen.queryByText(source)).not.toBeInTheDocument();

    fireEvent.click(card);
    const detail = within(screen.getByTestId("route-detail-c1"));
    for (const [label, stop] of [
      ["엘리베이터 7번 출입구", "승차충무로역"],
      ["엘리베이터 4번 출입구", "하차동대문 역사문화공원(DDP)"],
      ["엘리베이터 1번 출입구", "승차동대문역사문화공원역"],
      ["엘리베이터 1번 출입구 외 1곳", "하차잠실(송파구청)"],
    ]) {
      expect(detail.getByText(label).closest("p")).toHaveTextContent(stop);
    }
    expect(detail.getByText("확인하지 못한 정보")).toBeInTheDocument();
    expect(detail.getByText(unverifiedWalk)).toBeInTheDocument();
    expect(detail.getByText(source)).toBeInTheDocument();
  });

  it("shows a blocked elevator at the matching subway stop even when its line label differs", async () => {
    const card = await openAccessibleRecommendation({
      ...ROUTE.route_candidates[0],
      accessible_status: "blocked",
      accessibility_reason: "신당역 엘리베이터 점검 중이에요",
      legs: [
        { mode: "bus", duration_min: 5, stops: [{ name: "신당역" }, { name: "신당역 앞" }] },
        { mode: "subway", duration_min: 12, line: "6호선", stops: [{ name: "신당역" }, { name: "응암역" }] },
      ],
      elevator_status: [
        { station: "신당", line: "2호선", role: "alight", status: "available", exits: ["1번 출입구"] },
        { station: "신당", line: "2호선", role: "board", status: "maintenance", exits: [], maintenance_exits: ["2번 출입구"] },
      ],
    });

    expect(within(card).getByText("점검·없음 역 포함")).toBeInTheDocument();
    fireEvent.click(card);
    const detail = within(screen.getByTestId("route-detail-c1"));
    expect(detail.getByText("엘리베이터 점검 중(2번 출입구)").closest("p")).toHaveTextContent("승차신당역");
    expect(detail.queryByText("엘리베이터 1번 출입구")).not.toBeInTheDocument();
  });

  it("keeps a legacy accessible route detail without elevator information", async () => {
    const card = await openAccessibleRecommendation(ROUTE.route_candidates[0]);
    fireEvent.click(card);

    expect(screen.queryByText(/엘리베이터|승강기|일부 역 확인|점검·없음 역 포함/)).not.toBeInTheDocument();
    const detail = screen.getByTestId("route-detail-c1");
    expect(detail).toHaveTextContent("승차시청역");
    expect(detail).toHaveTextContent("하차서울역");
    expect(within(detail).queryByText("확인하지 못한 정보")).not.toBeInTheDocument();
  });

  it.each([
    { status: "partially_verified", elevator: undefined, badge: "승강기 확인 대상 없음", detailLabel: undefined },
    { status: "partially_verified", elevator: "available", badge: "일부 역 확인", detailLabel: "엘리베이터 이용 가능" },
    { status: "unverified", elevator: "unknown", badge: "승강기 정보 미확인", detailLabel: "승강기 정보 없음" },
    { status: "blocked", elevator: "none", badge: "점검·없음 역 포함", detailLabel: "지상 엘리베이터 없음" },
    { status: "blocked", elevator: "maintenance", badge: "점검·없음 역 포함", detailLabel: "엘리베이터 점검 중" },
  ] as const)("shows the accessible route badge for elevator status $elevator", async ({ status, elevator, badge, detailLabel }) => {
    const card = await openAccessibleRecommendation({
      ...ROUTE.route_candidates[0],
      legs: elevator ? ROUTE.route_candidates[0].legs : [{ mode: "walk", duration_min: 6 }],
      accessible_status: status,
      elevator_status: elevator ? [{ station: "시청", status: elevator }] : [],
    });

    expect(within(card).getByText(badge)).toBeInTheDocument();
    fireEvent.click(card);
    if (detailLabel) {
      expect(screen.getByText(detailLabel).closest("p")).toHaveTextContent("승차시청역");
    } else {
      expect(screen.queryByText(/지하철 승강기 정보 출처/)).not.toBeInTheDocument();
    }
  });

  it("marks Kakao walking distance as an estimate", async () => {
    reply({ ...ROUTE, provider: "kakao", route_recommendations: {
      fastest: { status: "available", candidate_id: "c1", reason: "가장 빠름" },
    } });
    window.history.replaceState(null, "", `/routes/return?${new URLSearchParams(ACCESS)}`);
    render(<ReturnRouteView routeId={ACCESS.id} />);
    await flush();

    expect(screen.getAllByText("도보 약 650m").length).toBeGreaterThan(0);
    expect(screen.queryByText("도보 650m")).not.toBeInTheDocument();
  });

  it("stops lookups when leaving the page", async () => {
    const { unmount } = await openWithFestival();
    reply(QUEUED, 202);
    fetchApi.mockImplementationOnce(() => new Promise(() => {}));
    findRoute();
    await flush(2000);
    const signal = fetchApi.mock.calls[2][1]?.signal;

    unmount();
    await flush(20_000);

    expect(signal?.aborted).toBe(true);
    expect(fetchApi).toHaveBeenCalledTimes(3);
  });

  it("shows five criteria from one request and displays TMAP attribution", async () => {
    await openWithFestival();
    reply({ ...ROUTE, provider: "tmap", provider_tier: "primary", route_recommendations: {
      fastest: { status: "available", candidate_id: "c1", reason: "가장 빠름" },
      min_walk: { status: "available", candidate_id: "c1", reason: "도보 최소" },
      fewest_transfers: { status: "available", candidate_id: "c1", reason: "환승 최소" },
      less_crowded: { status: "insufficient", candidate_id: null, reason: "혼잡 근거 부족" },
      accessible: { status: "insufficient", candidate_id: null, reason: "편의 근거 부족" },
    } });

    findRoute();
    await flush();

    expect(submittedRequest(1)).toMatchObject({ route_preference: "fastest" });
    expect(fetchApi).toHaveBeenCalledTimes(2);
    for (const label of ["가장 빠른", "도보 최소", "환승 최소", "혼잡 적은", "이동 편한"]) {
      expect(screen.getAllByText(new RegExp(label)).length).toBeGreaterThan(0);
    }
    expect(screen.getByText("경로 정보: TMAP")).toBeInTheDocument();
  });

  it("compares existing TMAP candidates when the backend has not sent recommendation IDs", async () => {
    await openWithFestival();
    const first = ROUTE.route_candidates[0];
    const second = { ...first, candidate_id: "c2", summary: "짧은 도보 경로", duration_min: 46, walk_m: 200, transfers: 1 };
    const third = { ...first, candidate_id: "c3", summary: "무환승 경로", duration_min: 50, walk_m: 500, transfers: 0 };
    reply({ ...ROUTE, provider: "tmap", route_recommendations: undefined, route_candidates: [first, second, third] });

    findRoute();
    await flush();

    expect(fetchApi).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: /도보 최소 · 짧은 도보 경로/ }));
    expect(screen.getByTestId("route-detail-c2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /환승 최소 · 무환승 경로/ }));
    expect(screen.getByTestId("route-detail-c3")).toBeInTheDocument();
    expect(screen.getByText("혼잡 적은").closest("li")).toHaveTextContent("준비 중");
    expect(fetchApi).toHaveBeenCalledTimes(2);
  });

  it("selects the v2 recommendation among three candidates and keeps the map, card, and other buttons aligned", async () => {
    await openWithFestival();
    const first = ROUTE.route_candidates[0];
    const second = { ...first, candidate_id: "c2", summary: "두 번째 경로", duration_min: 42 };
    const third = { ...first, candidate_id: "c3", summary: "혼잡 비교 경로", duration_min: 44,
      legs: [{ mode: "walk", duration_min: 7, path: [[37.5759, 126.9768], [37.58, 126.99]] }] };
    const evidence = { status: "comparable", score: 21.4,
      components: { P: 20, S: 30, R: null, T: 10, F: 0 },
      coverage: { P_time: 0.8, P_distance: 0.7, S: 0.9 },
      signals: { P: { status: "available", areas: [{ status: "available", level: "보통", source: "seoul_citydata", observed_at: "2026-12-02T18:00:00+09:00" }] },
        S: { status: "available", points: [{ status: "available", level: "여유", source: "seoul_citydata", observed_at: "2026-12-02T18:00:00+09:00" }] },
        R: { status: "not_applicable", score: null, included_in_score: false } } };
    reply({ ...ROUTE, is_mock: false, score_version: "crowd-v2", crowd_comparison_status: "compared",
      crowd_evidence_kind: "observed", recommended_candidate_id: "c3",
      ranked_comparable_candidate_ids: ["c3", "c1"],
      comparison_scope: "comparable_subset",
      excluded_candidates: [{ candidate_id: "c2", reasons: ["insufficient_walk_observation"] }],
      crowd_collection_diagnostics: { status: "complete", common_observed_area_codes: ["A"],
        coverage_gap: { P_time_rate: 0.2, P_distance_rate: 0.1, S_rate: 0.2 },
        candidate_area_observation: [{ candidate_id: "c3", provided_walk_distance_m: 200,
          provided_walk_minutes: 4, observed_walk_distance_m: 160, observed_walk_minutes: 3.2,
          station_target_points: 2, station_fresh_points: 2, station_scored_points: 1,
          common_observed_area_codes: ["A"], individual_observed_area_codes: ["B"],
          areas: [{ area_id: "B", walk_distance_m: 100, walk_minutes: 2,
            observed_walk_distance_m: 60, observed_walk_minutes: 1.2,
            station_target_points: 1, station_fresh_points: 1, station_scored_points: 1 }] }] },
      route_candidates: [first, second, { ...third, crowd_evidence_v2: evidence }],
      route_recommendations: { ...ROUTE.route_recommendations,
        less_crowded: { status: "available", candidate_id: "c3", reason: "관측된 구간을 비교했어요." },
        min_walk: { status: "available", candidate_id: "c2", reason: "도보 최소" } } });

    findRoute();
    await flush();
    const crowdCard = screen.getByRole("button", { name: /혼잡 적은 · 혼잡 비교 경로/ });
    expect(crowdCard).toHaveTextContent("전체 3개 중 비교 가능한 2개 후보에서만 추천했어요.");
    fireEvent.click(crowdCard);
    expect(crowdCard).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("route-detail-c3")).toBeInTheDocument();
    expect(map.mock.lastCall?.[0].styledPolylines).toEqual([
      expect.objectContaining({ id: "walk-0", path: third.legs[0].path }),
    ]);
    expect(screen.getAllByRole("region", { name: "실제 관측 혼잡 정보" })[0]).toHaveTextContent("혼잡 비교 점수 21.40점");
    expect(screen.getAllByRole("region", { name: "실제 관측 혼잡 정보" })[0]).toHaveTextContent("지하철역 주변 인구 혼잡도");
    expect(screen.getAllByRole("region", { name: "실제 관측 혼잡 정보" })[0]).toHaveTextContent("서울시 실시간 도시데이터");
    expect(screen.getAllByRole("region", { name: "실제 관측 혼잡 정보" })[0]).toHaveTextContent("12월 2일 오후 6:00");
    const diagnostics = screen.getByRole("region", { name: "경로별 혼잡 관측 진단" });
    expect(diagnostics).toHaveTextContent("후보 간 관측률 격차: 보행 시간 20%");
    fireEvent.click(screen.getByText(/경로 2 · 두 번째 경로/));
    expect(diagnostics).toHaveTextContent("비교 제외·보류 사유: 보행 관측 부족");
    fireEvent.click(screen.getByText(/경로 3 · 혼잡 비교 경로/));
    expect(diagnostics).toHaveTextContent("공통 구역: A · 일부 후보만 관측한 구역: B");
    expect(diagnostics).toHaveTextContent("B: 도보 60/100m, 1.2/2분 · 역 1/1점");
    fireEvent.click(screen.getByRole("button", { name: /도보 최소 · 두 번째 경로/ }));
    expect(screen.getByTestId("route-detail-c2")).toBeInTheDocument();
    expect(screen.getByTestId("route-detail-c2")).not.toHaveTextContent("보행 구간 주변 인구 혼잡도");
    expect(fetchApi).toHaveBeenCalledTimes(2);
  });

  it("keeps v2 insufficient and legacy responses on the default route without a crowd fallback", async () => {
    await openWithFestival();
    reply({ ...ROUTE, is_mock: false, score_version: "crowd-v2", crowd_comparison_status: "insufficient",
      crowd_comparison_reason: "population_collection_timeout", recommended_candidate_id: null,
      route_recommendations: { ...ROUTE.route_recommendations, less_crowded: { status: "insufficient", candidate_id: null, reason: "internal" } } });
    findRoute();
    await flush();
    expect(screen.getByText("혼잡 적은").closest("li")).toHaveTextContent("혼잡 정보 조회 시간이 부족해 기본 경로를 보여드려요.");
    expect(screen.getByRole("button", { name: /가장 빠른/ })).toHaveAttribute("aria-pressed", "true");
    expect(fetchApi).toHaveBeenCalledTimes(2);
  });

  it("shows observed partial evidence after a coverage gap without inventing a recommendation", async () => {
    await openWithFestival();
    const first = { ...ROUTE.route_candidates[0], crowd_evidence_v2: {
      status: "insufficient", score: null, coverage_scope: "provided_walk_only" as const,
      coverage: { P_time: 1, P_distance: 1, S: 0.75 },
      signals: { P: { status: "available", areas: [{ status: "available", level: "여유", source: "seoul_citydata", observed_at: "2026-12-03T11:05:00+09:00" }] },
        S: { status: "available", points: [{ status: "available", level: "붐빔", source: "seoul_citydata", observed_at: "2026-12-03T11:05:00+09:00" }] } } } };
    const second = { ...ROUTE.route_candidates[0], candidate_id: "c2", summary: "관측 없는 경로", duration_min: 42 };
    reply({ ...ROUTE, is_mock: false, score_version: "crowd-v2", crowd_evidence_kind: "observed",
      crowd_comparison_status: "insufficient", crowd_comparison_reason: "coverage_gap", recommended_candidate_id: null,
      route_candidates: [first, second], route_recommendations: { ...ROUTE.route_recommendations,
        less_crowded: { status: "insufficient", candidate_id: null, reason: "coverage gap" } } });
    findRoute();
    await flush();
    expect(screen.getByText("혼잡 적은").closest("li")).toHaveTextContent("관측 범위가 달라");
    expect(screen.getByText("혼잡 적은").closest("li")).toHaveTextContent("준비 중");
    fireEvent.click(screen.getByText(/경로 1 ·/));
    const evidence = screen.getByRole("region", { name: "실제 관측 혼잡 정보" });
    expect(evidence).toHaveTextContent("제공된 도보 시간 관측 100% · 거리 관측 100%");
    expect(evidence).toHaveTextContent("대상 역 관측 75%");
    expect(evidence).toHaveTextContent("확인된 구간의 혼잡 정보");
    expect(evidence).not.toHaveTextContent("혼잡 비교 점수");
    expect(evidence).toHaveTextContent("12월 3일 오전 11:05");
    expect(screen.getByText("여유")).toHaveClass("bg-crowd-green");
    expect(screen.getByText("붐빔")).toHaveClass("bg-crowd-red");
    fireEvent.click(screen.getByText(/경로 2 · 관측 없는 경로/));
    expect(screen.getByText("관측 정보 없음")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /가장 빠른/ }));
    expect(screen.getByTestId("route-detail-c1")).toHaveTextContent("보행 구간 주변 인구 혼잡도");
    expect(screen.getByTestId("route-detail-c1")).toHaveTextContent("첫·끝 도보가 제공되지 않아");
    expect(screen.getByText("혼잡 적은").closest("li")).toHaveTextContent("준비 중");
  });

  it("does not present synthetic v2 evidence as observed crowd information", async () => {
    await openWithFestival();
    const candidate = { ...ROUTE.route_candidates[0], crowd_evidence_v2: { status: "comparable", score: 15 } };
    reply({ ...ROUTE, is_mock: true, score_version: "crowd-v2", crowd_comparison_status: "compared",
      crowd_evidence_kind: "synthetic", recommended_candidate_id: "c1", route_candidates: [candidate],
      route_recommendations: { ...ROUTE.route_recommendations,
        less_crowded: { status: "available", candidate_id: "c1", reason: "synthetic" } } });
    findRoute();
    await flush();
    expect(screen.getByText("혼잡 적은").closest("li")).toHaveTextContent("준비 중");
    expect(screen.queryByRole("region", { name: "실제 관측 혼잡 정보" })).not.toBeInTheDocument();
  });

  it("uses the same v2 recommendation after A04 acceptance and A05 completion", async () => {
    await openWithFestival();
    const first = ROUTE.route_candidates[0];
    const second = { ...first, candidate_id: "c2", summary: "관측 경로", crowd_evidence_v2: { status: "comparable", score: 30 } };
    reply(QUEUED, 202);
    reply({ ...ROUTE, is_mock: false, score_version: "crowd-v2", crowd_comparison_status: "compared",
      crowd_evidence_kind: "observed", recommended_candidate_id: "c2", route_candidates: [first, second],
      route_recommendations: { ...ROUTE.route_recommendations,
        less_crowded: { status: "available", candidate_id: "c2", reason: "관측된 구간을 비교했어요." } } });
    findRoute();
    await flush(2000);
    fireEvent.click(screen.getByRole("button", { name: /혼잡 적은 · 관측 경로/ }));
    expect(screen.getByTestId("route-detail-c2")).toBeInTheDocument();
    expect(fetchApi).toHaveBeenCalledTimes(3);
    expect(fetchApi.mock.calls[2][1]?.method).toBe("GET");
  });

  it("loads selected bus and nearby UTIC reference once without changing the recommendation", async () => {
    storeRouteAccess(ACCESS);
    reply({ ...ROUTE, direction: "return", provider: "tmap" });
    render(<ReturnRouteView routeId={ACCESS.id} />);
    await flush();
    const selected = { ...ROUTE, direction: "return", provider: "tmap",
      route_candidates: [{ ...ROUTE.route_candidates[0], mode_evidence: { bus_crowding: {
        status: "available", source: "seoul_bus_15000314", legs: [{ leg_index: 1, status: "available",
          fetched_at: "2026-12-10T12:00:00+09:00", arrivals: [{ arrival_order: 1, crowding: "보통" }] }] } } }],
      traffic_incidents_reference: { status: "available", source: "police_utic", observed_at: "2026-12-10T12:00:00+09:00",
        items: [{ type: "construction", title: "주변 공사", distance_m: 80, impact: "nearby_unverified" }] },
      subway_onboard_reference: { source: "seoul_metro_2026_q3_historical", status: "unobserved",
        kind: "historical_30min_station_average", included_in_score: false, whole_route_observed: false,
        external_api_calls: 0, legs: [{ leg_index: 0, status: "unmatched", reason: "missing_verified_direction",
          value_pct: null, whole_leg_observed: false }] },
      road_traffic_observation: { status: "available", source: "seoul_topis", external_api_calls: 0,
        candidate_road_observations: [{ candidate_id: "c1", status: "observed", bus_distance_m: 400,
          observed_distance_m: 200, distance_coverage: 0.5, bus_duration_min: 5,
          observed_duration_min: null, time_coverage: null, legs: [{ status: "mapped", interior_link_count: 1,
            links: [{ speed_kmh: 21.6, road_level: "서행", received_at: "2026-12-10T12:00:00+09:00" }] }] }] } };
    reply(selected);
    fireEvent.click(screen.getByRole("button", { name: "추가 교통 정보 확인" }));
    await flush();
    const section = screen.getByRole("region", { name: "선택 경로 추가 교통 정보" });
    expect(section).toHaveTextContent("1번째 도착 예정 보통");
    expect(section).toHaveTextContent("주변 공사");
    expect(section).toHaveTextContent("직접 영향 미확인");
    expect(section).toHaveTextContent("거리 관측률 50%");
    expect(section).toHaveTextContent("시간 관측률 미확인");
    expect(section).toHaveTextContent("2026년 9월 30분 평균");
    expect(section).toHaveTextContent("missing_verified_direction");
    expect(section).toHaveTextContent("서행 21.6km/h");
    expect(screen.getByRole("button", { name: /가장 빠른/ })).toHaveAttribute("aria-pressed", "true");
    expect(fetchApi).toHaveBeenCalledTimes(2);
    expect(String(fetchApi.mock.calls[1][0])).toContain("candidate_id=c1");
  });
});

describe("Kakao selected bus reference", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
    window.sessionStorage.clear();
    vi.useFakeTimers();
    vi.stubGlobal("fetch", fetchApi);
    vi.stubEnv("NEXT_PUBLIC_API_BASE", "http://localhost:8000/api/v1");
    fetchApi.mockReset();
    resetMockDataDetected();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("uses the Kakao response token and labels route distribution separately", async () => {
    await openWithFestival();
    const kakao = { ...ROUTE, provider: "kakao", direction: "return", is_mock: false };
    fetchApi.mockResolvedValueOnce(new Response(JSON.stringify(kakao), { status: 200,
      headers: { "Content-Type": "application/json", "X-Route-Access-Token": ACCESS.token } }));
    findRoute();
    await flush();
    expect(window.sessionStorage.getItem(`noldaga.return-route.${ACCESS.id}`)).toBe(ACCESS.token);
    reply({ ...kakao, route_candidates: [{ ...kakao.route_candidates[0], mode_evidence: { bus_crowding: {
      status: "available", source: "seoul_bus_bis_verified", legs: [{ leg_index: 1, status: "available",
        arrivals: [], vehicle_reference: { status: "distribution", scope: "route_running_vehicles",
          distribution: { "여유": 2 }, crowding_vehicle_count: 2, observed_vehicle_count: 3,
          latest_observed_at: "2026-12-11T12:00:00+09:00" } }] } } }] });
    fireEvent.click(screen.getByRole("button", { name: "추가 교통 정보 확인" }));
    await flush();
    const section = screen.getByRole("region", { name: "선택 경로 추가 교통 정보" });
    expect(section).toHaveTextContent("탑승 차량 미확인");
    expect(section).toHaveTextContent("여유 2대");
    expect(section).toHaveTextContent("관측 2/3대");
    expect(String(fetchApi.mock.calls[2][0])).toContain("candidate_id=c1");
    expect(new Headers(fetchApi.mock.calls[2][1]?.headers).get("X-Route-Access-Token")).toBe(ACCESS.token);
  });
});

describe("v2 crowd recommendation guards", () => {
  it.each([
    ["missing_access_walk", "출발·도착 도보 구간"],
    ["insufficient_walk_observation", "신선한 보행·역 주변"],
    ["population_area_budget_exceeded", "확인할 구역이 많아"],
  ])("explains %s without guessing a route", (reason, message) => {
    expect(crowdUnavailableReason(reason)).toContain(message);
  });

  it("does not use a legacy crowd score when v2 fields are absent", () => {
    const route: ReadyRoute = { ...ROUTE, is_mock: false, crowd_comparison_status: "compared",
      route_recommendations: { ...ROUTE.route_recommendations, less_crowded: undefined },
      route_candidates: [{ ...ROUTE.route_candidates[0], crowd_evidence: { status: "comparable", score: 95 } }] };
    expect(recommendationForRoute(route, "less_crowded")).toMatchObject({ status: "insufficient", candidate_id: null });
  });
});
