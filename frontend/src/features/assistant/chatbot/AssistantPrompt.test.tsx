import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { RouterContext } from "next/dist/shared/lib/router-context.shared-runtime";
import type { NextRouter } from "next/router";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import HomePage from "@/app/page";
import ReturnRoutePage from "@/app/routes/return/page";
import { FestivalAiPrompt } from "@/features/festivals/detail/FestivalAiPrompt";
import { AssistantHub } from "./AssistantHub";
import { AssistantPrompt } from "./AssistantPrompt";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ back: vi.fn(), push }) }));
vi.mock("@/components/KakaoMap", () => ({ KakaoMap: () => null }));

const fetchApi = vi.fn<typeof fetch>();
const run = {
  run_id: "run_test01",
  conversation_id: "cv_test01",
  run_access_token: "fixture-run-token",
};
const route = { route_request_id: "rr_test01", route_access_token: "fixture-route-token" };
const festival = { festival_id: "fst_route01", name: "겨울빛 축제", venue_name: "겨울빛광장" };

function reply(body: unknown, status = 200) {
  fetchApi.mockResolvedValueOnce(Response.json(body, { status }));
}

function submit(question: string) {
  fireEvent.change(screen.getByRole("textbox", { name: "AI 질문 입력" }), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "AI에게 질문하기" }));
}

async function advance(ms: number) {
  await act(async () => vi.advanceTimersByTimeAsync(ms));
}

function returnLink() {
  return screen.getByRole("link", { name: "귀가 보기" });
}

function renderNavigableAssistant() {
  const router = {
    push: (href: string) => window.history.pushState(null, "", href),
  } as NextRouter;
  return render(<RouterContext.Provider value={router}><AssistantHub /></RouterContext.Provider>);
}

async function openReturnPage() {
  const searchParams = Object.fromEntries(new URLSearchParams(window.location.search));
  render(<StrictMode>{await ReturnRoutePage({ searchParams: Promise.resolve(searchParams) })}</StrictMode>);
  await advance(0);
}

function returnRequests() {
  return fetchApi.mock.calls.filter(([url]) => /\/routes\/return(?:[/?]|$)/.test(String(url)));
}

describe("F9 assistant flow", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
    window.sessionStorage.clear();
    window.localStorage.clear();
    vi.useFakeTimers();
    fetchApi.mockReset();
    push.mockImplementation((href: string) => window.history.pushState(null, "", href));
    push.mockClear();
    vi.stubGlobal("fetch", fetchApi);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it.each([
    ["축제를 골라 지금 혼잡도 확인하기", "현재 혼잡도"],
    ["축제를 골라 오늘 날씨 확인하기", "오늘 날씨"],
  ])("asks about the chosen festival from the example %s", async (example, subject) => {
    render(<AssistantHub />);
    const send = screen.getByRole("button", { name: "AI에게 질문하기" });
    fireEvent.click(screen.getByRole("button", { name: example }));
    expect(send).toBeDisabled();
    expect(fetchApi).not.toHaveBeenCalled();

    reply({ items: [festival] });
    fireEvent.click(screen.getByRole("button", { name: /축제 검색 및 선택/ }));
    await advance(0);
    fireEvent.click(screen.getByRole("button", { name: /겨울빛 축제/ }));

    const question = screen.getByRole<HTMLInputElement>("textbox", { name: "AI 질문 입력" });
    const message = question.value;
    expect(message).toContain(festival.name);
    expect(message).toContain(subject);
    expect(send).toBeEnabled();

    reply(run, 202);
    fireEvent.click(send);
    const [, request] = fetchApi.mock.calls[1];
    expect(JSON.parse(String(request?.body))).toMatchObject({
      message,
      context: { festival_id: festival.festival_id },
    });
  });

  it("requires a destination before sending the return example from a festival page", () => {
    window.history.replaceState(null, "", `/assistant?festival_id=${festival.festival_id}`);
    render(<AssistantHub />);
    fireEvent.click(screen.getByRole("button", { name: /출발 축제와 목적지를 넣어/ }));

    const destination = screen.getByRole("textbox", { name: "귀가 목적지" });
    const send = screen.getByRole("button", { name: "AI에게 질문하기" });
    expect(destination).toHaveFocus();
    expect(send).toBeDisabled();
    expect(fetchApi).not.toHaveBeenCalled();

    fireEvent.change(destination, { target: { value: "서울역" } });
    reply(run, 202);
    fireEvent.click(send);
    const [, request] = fetchApi.mock.calls[0];
    expect(JSON.parse(String(request?.body))).toMatchObject({
      message: "선택한 축제에서 서울역까지 귀가하는 경로를 알려줘.",
      context: { festival_id: festival.festival_id, destination: { type: "place", query: "서울역" } },
    });
  });

  it("shows the selected festival edition and its specific reference links", async () => {
    render(<AssistantPrompt festivalId="fst_k01gwang2026" />);
    reply(run, 202);
    reply({
      run_status: "succeeded",
      answer: "행사 요금은 무료입니다.",
      evidence: [{
        ref: "festival-guide",
        title: "광화문 마켓 이용 안내",
        authored_by: "team",
        source_url: "https://example.test/general-guide",
        festival_edition: {
          festival_title: "2026 광화문 마켓", edition_number: 5,
          starts_on: "2026-12-11", ends_on: "2027-01-10",
        },
        references: [
          { title: "서울시 축제 안내", publisher: "서울특별시", url: "https://example.test/event-info" },
          { title: "관광 안내", publisher: "서울 공식 관광정보", url: "https://example.test/tourism" },
        ],
      }],
    });
    submit("2026 광화문 마켓은 입장료가 있나요?");
    await advance(1000);

    expect(screen.getByText(/개최 회차 · 2026 광화문 마켓 제5회 · 2026-12-11 ~ 2027-01-10/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "서울시 축제 안내" })).toHaveAttribute("href", "https://example.test/event-info");
    expect(screen.getByRole("link", { name: "관광 안내" })).toHaveAttribute("href", "https://example.test/tourism");
    expect(screen.queryByRole("link", { name: "광화문 마켓 이용 안내" })).not.toBeInTheDocument();
  });

  it("shows cited guides with their authors and only links to safe HTTPS sources", async () => {
    render(<AssistantPrompt festivalId={festival.festival_id} />);
    reply(run, 202);
    reply({
      run_status: "succeeded",
      answer: "동행은 사람이 많은 장소에서 만나세요.",
      evidence: [
        { ref: "K04-01", title: "동행 안전 안내", authored_by: "team", source_url: "https://example.test/safety", source_checked_on: "2026-12-11" },
        { ref: "official", title: "공식 안전 자료", authored_by: "source", publisher: "시험 기관", source_url: "javascript:alert(1)" },
        { ref: "K04-01", title: "중복 인용" },
        { ref: "legacy", provider: "festival_db" },
      ],
    });
    submit("처음 만나는 동행과 어디서 만나면 좋을까요?");
    await advance(1000);

    expect(screen.getByRole("region", { name: "참고 출처" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "동행 안전 안내" })).toHaveAttribute("href", "https://example.test/safety");
    expect(screen.getByText("놀다가 운영팀 작성 · 확인일 2026-12-11")).toBeInTheDocument();
    expect(screen.getByText("출처 기관 작성 · 시험 기관")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "공식 안전 자료" })).not.toBeInTheDocument();
    expect(screen.queryByText("중복 인용")).not.toBeInTheDocument();
  });

  it("uses the confirmed destination, then follows the same route in chat and A05", async () => {
    window.history.replaceState(null, "", "/assistant?festival_id=fst_test01");
    reply(run, 202);
    reply({ run_status: "succeeded", answer: "귀가 경로를 찾았어요.", route_festival_id: festival.festival_id, ...route });
    render(<AssistantHub />);
    fireEvent.click(screen.getByRole("button", { name: /출발 축제와 목적지를 넣어/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "귀가 목적지" }), {
      target: { value: " 서울역 " },
    });
    submit("서울역으로 귀가하고 싶어요");
    await advance(1000);

    expect(JSON.parse(String(fetchApi.mock.calls[0][1]?.body)).context).toEqual({
      festival_id: "fst_test01",
      destination: { type: "place", query: "서울역" },
    });
    expect(screen.getByText("귀가 경로를 찾았어요.")).toBeInTheDocument();
    expect(returnLink()).toHaveAttribute("href", `/routes/return?id=${route.route_request_id}`);

    reply({ ...run, run_id: "run_test02" }, 202);
    reply({ run_status: "succeeded", answer: "같은 귀가 경로를 확인했어요.", ...route });
    submit("귀가 경로 상태를 다시 확인해줘");
    await advance(1000);
    const followUp = fetchApi.mock.calls[2][1];
    expect(JSON.parse(String(followUp?.body))).toMatchObject({
      conversation_id: run.conversation_id,
      context: { festival_id: "fst_test01", route_request_id: route.route_request_id },
    });
    expect(JSON.parse(String(followUp?.body)).context).not.toHaveProperty("destination");
    expect(new Headers(followUp?.headers).get("X-Run-Access-Token")).toBe(run.run_access_token);

    const href = screen.getByRole("link", { name: "귀가 보기" }).getAttribute("href")!;
    expect(href).toBe("/routes/return?id=" + route.route_request_id);
    cleanup();
    window.history.replaceState(null, "", href);
    reply({
      route_request_id: route.route_request_id,
      route_status: "ready",
      travel_mode: "transit",
      origin: { name: "테스트광장" },
      destination: { label: "서울역" },
      route_candidates: [{ candidate_id: "c1", duration_min: 12, walk_m: 100, transfers: 0, legs: [] }],
    });
    render(await ReturnRoutePage({ searchParams: Promise.resolve({ id: route.route_request_id }) }));
    await advance(0);

    const [url, options] = fetchApi.mock.calls[4];
    expect(String(url)).toMatch(/\/routes\/return\/rr_test01$/);
    expect(new Headers(options?.headers).get("X-Route-Access-Token")).toBe(route.route_access_token);
    expect(screen.getAllByRole("button", { name: /12분/ }).length).toBeGreaterThan(0);
  });

  it("opens the map results using the same festival and destination when chat cannot reopen a route", async () => {
    window.history.replaceState(null, "", "/assistant?festival_id=fst_test01");
    reply(run, 202);
    reply({
      run_status: "succeeded",
      answer: "귀가 화면에서 경로를 확인해 주세요.",
      route_request_id: route.route_request_id,
      route: { status: "ready", requery_available: false },
    });
    render(<AssistantHub />);
    fireEvent.click(screen.getByRole("button", { name: /출발 축제와 목적지를 넣어/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "귀가 목적지" }), {
      target: { value: "강남역" },
    });
    submit("테스트 축제에서 강남역까지 귀가하는 경로를 알려줘.");
    await advance(1000);
    fireEvent.click(screen.getByRole("link", { name: "귀가 보기" }));

    const url = new URL(push.mock.calls[0][0], window.location.origin);
    expect(url.searchParams.get("direction")).toBe("return");
    expect(url.href).not.toContain(encodeURIComponent("강남역"));
    cleanup();

    reply({ festival_id: "fst_test01", name: "테스트 축제" });
    reply({
      route_request_id: route.route_request_id,
      route_status: "ready",
      travel_mode: "transit",
      origin: { name: "테스트광장" },
      destination: { label: "강남역" },
      route_candidates: [{ candidate_id: "c1", duration_min: 12, walk_m: 100, transfers: 0, legs: [] }],
    });
    render(await ReturnRoutePage({
      searchParams: Promise.resolve(Object.fromEntries(url.searchParams)),
    }));
    await advance(0);

    const [requestUrl, options] = fetchApi.mock.calls[3];
    expect(String(requestUrl)).toMatch(/\/routes\/return$/);
    expect(JSON.parse(String(options?.body))).toMatchObject({
      request_id: url.searchParams.get("assistantRequest"),
      festival_id: "fst_test01",
      origin: { type: "festival" },
      destination: { type: "place", query: "강남역" },
    });
    expect(screen.getAllByRole("button", { name: /12분/ }).length).toBeGreaterThan(0);
  });

  it("opens inferred destination results with one click and automatically requests the route", async () => {
    window.history.replaceState(null, "", "/assistant?festival_id=fst_chat01");
    reply({ ...run, inferred_destination: "  서울시립미술관  " }, 202);
    reply({ run_status: "succeeded", answer: "귀가 경로를 확인해 주세요.", route_festival_id: festival.festival_id });
    const assistant = renderNavigableAssistant();
    submit("축제 끝나면 서울시립미술관에 어떻게 가?");
    await advance(1000);
    fireEvent.click(returnLink());
    expect(new URLSearchParams(window.location.search).get("assistantRequest")).toBeTruthy();
    assistant.unmount();
    reply(festival);
    reply({ route_status: "unavailable", error: { message: "경로를 찾지 못했어요." } });
    await openReturnPage();
    expect(returnRequests()).toHaveLength(1);
    expect(JSON.parse(String(returnRequests()[0][1]?.body))).toMatchObject({
      festival_id: festival.festival_id,
      origin: { type: "festival" },
      destination: { type: "place", query: "서울시립미술관" },
    });
  });

  it("looks up the handed-off destination once when the direct route action is selected", async () => {
    window.history.replaceState(null, "", `/assistant?festival_id=${festival.festival_id}`);
    reply({ ...run, inferred_destination: "서울역" }, 202);
    reply({ run_status: "succeeded", answer: "귀가 경로를 확인해 주세요.", route_festival_id: festival.festival_id });
    const assistant = renderNavigableAssistant();
    submit("서울역까지 귀가 경로 알려줘");
    await advance(1000);

    fireEvent.click(returnLink());
    expect(new URLSearchParams(window.location.search).get("assistantRequest")).toBeTruthy();
    expect(window.location.search).not.toContain(encodeURIComponent("서울역"));
    expect(JSON.stringify(window.sessionStorage)).not.toContain("서울역");
    assistant.unmount();

    reply(festival);
    reply({ route_status: "unavailable", error: { message: "경로를 찾지 못했어요." } });
    await openReturnPage();
    expect(returnRequests()).toHaveLength(1);
    expect(JSON.parse(String(returnRequests()[0][1]?.body))).toMatchObject({
      festival_id: festival.festival_id,
      origin: { type: "festival" },
      destination: { type: "place", query: "서울역" },
    });

    cleanup();
    reply(festival);
    await openReturnPage();
    expect(returnRequests()).toHaveLength(1);
  });

  it("prefers the typed destination and the chat festival when the answer finds no route", async () => {
    window.history.replaceState(null, "", `/assistant?festival_id=${festival.festival_id}`);
    reply({ ...run, inferred_destination: "다른 장소" }, 202);
    reply({ run_status: "succeeded", answer: "귀가 경로를 찾지 못했어요.", route_festival_id: "invalid" });
    const assistant = renderNavigableAssistant();
    fireEvent.click(screen.getByRole("button", { name: /출발 축제와 목적지를 넣어/ }));
    fireEvent.change(screen.getByLabelText("귀가 목적지"), { target: { value: " 서울역 " } });
    submit("귀가 경로를 알려줘");
    await advance(1000);

    expect(returnLink()).toHaveAttribute("href", `/routes/return?direction=return&festivalId=${festival.festival_id}`);
    fireEvent.click(returnLink());
    assistant.unmount();
    reply(festival);
    reply({ route_status: "unavailable", error: { message: "경로를 찾지 못했어요." } });
    await openReturnPage();
    expect(returnRequests()).toHaveLength(1);
    expect(JSON.parse(String(returnRequests()[0][1]?.body)).destination.query).toBe("서울역");
  });

  it("hands off the home example and continues with the chosen departure festival", async () => {
    const home = render(<AssistantPrompt />);
    fireEvent.click(screen.getByRole("button", { name: "예시 질문 새로고침" }));
    fireEvent.click(screen.getByRole("button", { name: "서울역으로 귀가하는 길 알려줘" }));
    expect(fetchApi).not.toHaveBeenCalled();
    home.unmount();

    reply({ ...run, inferred_destination: "서울역" }, 202);
    reply({ run_status: "succeeded", answer: "어느 축제인지 선택해 주세요." });
    render(<AssistantHub />);
    await advance(1000);
    expect(screen.getByText("어느 축제인지 선택해 주세요.")).toBeInTheDocument();
    expect(screen.getByText("서울역으로 귀가하는 길 알려줘")).toBeInTheDocument();

    reply({ items: [festival] });
    fireEvent.click(screen.getByRole("button", { name: /축제 검색 및 선택/ }));
    await advance(0);
    reply(run, 202);
    fireEvent.click(screen.getByRole("button", { name: /겨울빛 축제/ }));
    const submissions = fetchApi.mock.calls.filter(([url]) => String(url).endsWith("/assistant/query"));
    expect(submissions).toHaveLength(2);
    expect(JSON.parse(String(submissions[1][1]?.body))).toMatchObject({
      conversation_id: run.conversation_id,
      context: { festival_id: festival.festival_id, destination: { type: "place", query: "서울역" } },
    });
  });

  it("asks for a festival selection when the destination is known but the festival is not", async () => {
    reply({ ...run, inferred_destination: "서울역" }, 202);
    reply({ run_status: "succeeded", answer: "귀가 경로를 찾지 못했어요.", route_festival_id: null });
    const assistant = renderNavigableAssistant();
    submit("서울역으로 귀가하고 싶어요");
    await advance(1000);

    expect(returnLink()).toHaveAttribute("href", "/routes/return?direction=return");
    fireEvent.click(returnLink());
    assistant.unmount();
    await openReturnPage();
    expect(screen.getByLabelText("도착지")).toHaveValue("서울역");
    expect(screen.getByRole("button", { name: /축제 검색 및 선택/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "집으로 가는 길 찾기" }));
    expect(screen.getByRole("alert")).toHaveTextContent("축제를 검색해 선택해 주세요.");
    expect(fetchApi).toHaveBeenCalledTimes(2);
  });

  it.each(["kakao", "tmap"])("keeps the %s route link for follow-ups and replaces it for an inferred destination", async (provider) => {
    const kakao = provider === "kakao";
    const ready = { status: "ready", code: null, retry_after_s: null };
    const linkedRoute = {
      route_request_id: route.route_request_id,
      route_access_token: kakao ? null : route.route_access_token,
      route_festival_id: festival.festival_id,
    };
    const followupRoute = {
      ...linkedRoute,
      route: kakao ? { status: "failed", code: "ROUTE_SECONDARY_SYNC_ONLY", retry_after_s: null } : ready,
    };
    const context = { route_request_id: route.route_request_id };
    reply({ ...run, inferred_destination: "서울역" }, 202);
    reply({
      run_status: "succeeded", answer: "첫 귀가 답변", ...linkedRoute,
      route: kakao ? { ...ready, requery_available: false } : ready,
    });
    const assistant = renderNavigableAssistant();
    submit("서울역까지 가는 길 알려줘");
    await advance(1000);
    const savedHref = kakao
      ? `/routes/return?direction=return&festivalId=${festival.festival_id}`
      : `/routes/return?id=${route.route_request_id}`;
    expect(returnLink()).toHaveAttribute("href", savedHref);

    reply(run, 202);
    reply({
      run_status: "succeeded",
      answer: kakao ? "이 경로는 다시 조회할 수 없어요. 새 귀가 경로를 요청하거나 기존 귀가 화면을 확인해 주세요." : "같은 귀가 경로예요.",
      ...followupRoute,
    });
    submit("아까 경로 다시 알려줘");
    await advance(1000);
    expect(returnLink()).toHaveAttribute("href", savedHref);
    expect(JSON.parse(String(fetchApi.mock.calls[2][1]?.body)).context).toEqual(context);

    reply(run, 202);
    reply({ run_status: "succeeded", answer: "입장료는 무료예요.", ...followupRoute });
    submit("이 축제 입장료 얼마야?");
    await advance(1000);
    expect(returnLink()).toHaveAttribute("href", savedHref);
    expect(JSON.parse(String(fetchApi.mock.calls[4][1]?.body)).context).toEqual(context);

    reply({ ...run, inferred_destination: "용산역" }, 202);
    reply({ run_status: "succeeded", answer: "새로 물어본 경로예요.", route_festival_id: festival.festival_id });
    submit("용산역으로 가는 길");
    await advance(1000);
    expect(JSON.parse(String(fetchApi.mock.calls[6][1]?.body)).context).toEqual(context);
    expect(returnLink()).toHaveAttribute("href", `/routes/return?direction=return&festivalId=${festival.festival_id}`);

    reply(run, 202);
    reply({ run_status: "succeeded", answer: "축제 관련 답변" });
    submit("축제 일정 알려줘");
    await advance(1000);
    expect(JSON.parse(String(fetchApi.mock.calls[8][1]?.body)).context).toBeUndefined();
    fireEvent.click(returnLink());
    assistant.unmount();
    reply(festival);
    reply({ route_status: "unavailable", error: { message: "경로를 찾지 못했어요." } });
    await openReturnPage();
    expect(returnRequests()).toHaveLength(1);
    expect(JSON.parse(String(returnRequests()[0][1]?.body)).destination.query).toBe("용산역");
  });

  it("clears the old link for a typed destination and sends only the new destination", async () => {
    reply(run, 202);
    reply({ run_status: "succeeded", answer: "첫 귀가 답변", ...route });
    const assistant = renderNavigableAssistant();
    submit("서울역으로 가는 길");
    await advance(1000);
    expect(returnLink()).toHaveAttribute("href", `/routes/return?id=${route.route_request_id}`);

    reply({ ...run, inferred_destination: "수원역" }, 202);
    reply({ run_status: "succeeded", answer: "새 귀가 답변" });
    submit("수원역까지 귀가 경로 알려줘");
    expect(screen.queryByRole("link", { name: "귀가 보기" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("귀가 목적지")).not.toBeInTheDocument();
    await advance(1000);
    expect(JSON.parse(String(fetchApi.mock.calls[2][1]?.body)).context).toEqual({
      route_request_id: route.route_request_id,
    });
    fireEvent.click(returnLink());
    assistant.unmount();
    await openReturnPage();
    expect(screen.getByLabelText("도착지")).toHaveValue("수원역");
  });

  it.each([undefined, null, 42, "  ", "가".repeat(101)])("opens the return form with the festival for an absent or invalid destination (%s)", async (inferred_destination) => {
    reply({ ...run, inferred_destination }, 202);
    reply({ run_status: "succeeded", answer: "귀가 목적지를 알려주세요.", route_festival_id: festival.festival_id });
    render(<AssistantHub />);
    submit("귀가 경로를 알려줘");
    await advance(1000);
    expect(returnLink()).toHaveAttribute("href", `/routes/return?direction=return&festivalId=${festival.festival_id}`);
  });

  it("hands off the home question once in Strict Mode and opens the route with both access tokens", async () => {
    reply({ items: [] });
    reply({ items: [] });
    const home = render(<HomePage />);
    await advance(0);
    const festivalQueries = fetchApi.mock.calls.slice(0, 2).map(([url]) =>
      new URL(String(url), "http://localhost"),
    );
    expect(festivalQueries.map(({ pathname }) => pathname)).toEqual([
      "/api/v1/festivals/popular",
      "/api/v1/festivals/recent",
    ]);
    expect(festivalQueries.map(({ searchParams }) => searchParams.get("page_size"))).toEqual(["4", "4"]);

    reply(run, 202);
    reply({ run_status: "running" });
    reply({ run_status: "succeeded", answer: "경로를 찾았어요.", ...route });
    submit("서울역으로 귀가하는 길 알려줘");
    expect(new URLSearchParams(window.location.search).get("from")).toBe("home");
    expect(window.location.pathname).toBe("/assistant");
    expect(window.location.href).not.toContain(encodeURIComponent("서울역"));
    expect(fetchApi.mock.calls.filter(([url]) => String(url).endsWith("/assistant/query"))).toHaveLength(0);
    expect(screen.queryByText("경로를 찾았어요.")).not.toBeInTheDocument();
    home.unmount();

    render(<StrictMode><AssistantHub /></StrictMode>);
    await advance(0);
    expect(screen.getByRole("status")).toHaveTextContent("답변을 준비하고 있어요");
    await advance(1000);
    expect(fetchApi.mock.calls.filter(([url]) => String(url).endsWith("/assistant/query"))).toHaveLength(1);
    const [submitUrl, request] = fetchApi.mock.calls.find(([url]) => String(url).endsWith("/assistant/query"))!;
    expect(String(submitUrl)).toMatch(/\/assistant\/query$/);
    expect(JSON.parse(String(request?.body))).toMatchObject({ message: "서울역으로 귀가하는 길 알려줘" });
    const statusCall = fetchApi.mock.calls.find(([url]) => String(url).endsWith(`/assistant/runs/${run.run_id}`))!;
    expect(new Headers(statusCall[1]?.headers).get("X-Run-Access-Token")).toBe(run.run_access_token);

    await advance(1000);
    expect(screen.getByText("경로를 찾았어요.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "참고 출처" })).not.toBeInTheDocument();
    const href = returnLink().getAttribute("href")!;
    const url = new URL(href, "http://localhost");
    expect(url.pathname).toBe("/routes/return");
    expect(Object.fromEntries(url.searchParams)).toEqual({ id: route.route_request_id });
    window.history.replaceState(null, "", href);

    cleanup();
    reply({
      route_request_id: route.route_request_id,
      route_status: "ready",
      completed_valid_route: true,
      route_preference: "fastest",
      travel_mode: "transit",
      origin: { name: "테스트광장" },
      destination: { name: "서울역" },
      route_candidates: [{ candidate_id: "test", summary: "테스트 귀가 경로", duration_min: 12, walk_m: 100, transfers: 0, legs: [] }],
    });
    render(await ReturnRoutePage({ searchParams: Promise.resolve(Object.fromEntries(url.searchParams)) }));
    await advance(0);
    const [routeUrl, routeRequest] = fetchApi.mock.calls.find(([calledUrl]) =>
      String(calledUrl).endsWith(`/routes/return/${route.route_request_id}`),
    )!;
    expect(String(routeUrl)).toMatch(/\/routes\/return\/rr_test01$/);
    expect(new Headers(routeRequest?.headers).get("X-Route-Access-Token")).toBe(route.route_access_token);
    const matchingRouteOptions = screen.getAllByRole("button", { name: /12분/ });
    expect(matchingRouteOptions.length).toBeGreaterThan(0);
    expect(matchingRouteOptions.some((button) => button.getAttribute("aria-pressed") === "true")).toBe(true);
  });

  it.each(["submission", "lookup"])("F9 aborts a stalled %s after ten seconds and offers retry", async (step) => {
    const lookup = step === "lookup";
    if (lookup) reply(run, 202);
    fetchApi.mockImplementationOnce(() => new Promise(() => {}));
    render(<AssistantPrompt festivalId={festival.festival_id} />);
    submit("축제 찾아줘");
    if (lookup) await advance(1000);

    const signal = fetchApi.mock.lastCall?.[1]?.signal;
    await advance(9999);
    expect(screen.getByRole("status")).toHaveTextContent("생각 중…");
    await advance(1);
    expect(signal?.aborted).toBe(true);
    expect(screen.getByRole("alert")).toHaveTextContent("서버 응답 시간이 초과됐어요.");
    expect(screen.getByRole("button", { name: "다시 묻기" })).toBeEnabled();
  });

  it("preserves festival context and retries a failed answer with a new request ID", async () => {
    reply(run, 202);
    reply({ run_status: "failed", error: { message: "축제 정보를 조회하지 못했어요." } });
    render(<FestivalAiPrompt festivalId="fst_test01" />);
    submit("축제까지 어떻게 가요?");
    await advance(1000);
    expect(screen.getByRole("alert")).toHaveTextContent("축제 정보를 조회하지 못했어요.");

    reply(run, 202);
    reply({ run_status: "succeeded", answer: "축제 정보를 확인했어요." });
    fireEvent.click(screen.getByRole("button", { name: "다시 묻기" }));
    await advance(1000);
    const first = JSON.parse(String(fetchApi.mock.calls[0][1]?.body));
    const second = JSON.parse(String(fetchApi.mock.calls[2][1]?.body));
    expect(first.context).toEqual({ festival_id: "fst_test01" });
    expect(second).toEqual({ ...first, request_id: expect.any(String) });
    expect(second.request_id).not.toBe(first.request_id);
    expect(screen.getByRole("status")).toHaveTextContent("축제 정보를 확인했어요.");
  });

  it("continues follow-up questions in the same assistant conversation", async () => {
    reply(run, 202);
    reply({ run_status: "succeeded", answer: "첫 답변이에요." });
    render(<AssistantPrompt festivalId={festival.festival_id} />);
    submit("이번 주말 축제 추천해줘");
    await advance(1000);
    expect(screen.getByRole("status")).toHaveTextContent("첫 답변이에요.");

    const nextRun = {
      run_id: "run_test02",
      conversation_id: run.conversation_id,
      run_access_token: "fixture-next-token",
    };
    reply(nextRun, 202);
    reply({ run_status: "succeeded", answer: "그중에는 이 축제를 추천해요." });
    submit("그중에 가장 가까운 건 뭐야?");
    await advance(1000);

    const submissions = fetchApi.mock.calls.filter(([url]) =>
      String(url).endsWith("/assistant/query"),
    );
    expect(submissions).toHaveLength(2);
    const [, followUpRequest] = submissions[1];
    expect(JSON.parse(String(followUpRequest?.body))).toMatchObject({
      conversation_id: run.conversation_id,
      message: "그중에 가장 가까운 건 뭐야?",
    });
    expect(new Headers(followUpRequest?.headers).get("X-Run-Access-Token"))
      .toBe(run.run_access_token);
    expect(screen.getByRole("status")).toHaveTextContent("그중에는 이 축제를 추천해요.");
  });

  it("polls at one-second intervals and allows a real assistant up to sixty seconds", async () => {
    reply(run, 202);
    for (let i = 0; i < 60; i += 1) {
      reply({ run_status: "running" });
    }
    render(<AssistantPrompt festivalId={festival.festival_id} />);
    submit("축제 찾아줘");
    await advance(999);
    expect(fetchApi).toHaveBeenCalledTimes(1);
    await advance(59_001);
    expect(fetchApi).toHaveBeenCalledTimes(61);
    expect(screen.getByRole("alert")).toHaveTextContent("응답이 지연되고 있어요.");
    await advance(1000);
    expect(fetchApi).toHaveBeenCalledTimes(61);
  });
});
