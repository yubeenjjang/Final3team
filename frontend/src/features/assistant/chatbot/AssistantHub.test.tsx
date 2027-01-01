import { clearAssistantRouteLabels, readAssistantRouteLabels } from "@/features/routes/return/assistantRouteLabels";
import { readAssistantReturn } from "@/features/routes/return/returnRouteNavigation";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { listFestivals } from "@/features/festivals/explore/api";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import { AssistantHub } from "./AssistantHub";
import { askAssistant } from "./api";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ back: vi.fn(), push }) }));
vi.mock("@/features/festivals/explore/api", () => ({ listFestivals: vi.fn() }));
vi.mock("@/features/festivals/detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("./api", () => ({ askAssistant: vi.fn() }));
vi.mock("@/features/routes/return/api", () => ({ storeRouteAccess: vi.fn() }));

const ask = vi.mocked(askAssistant);

function submit(message: string) {
  fireEvent.change(screen.getByRole("textbox", { name: "AI 질문 입력" }), {
    target: { value: message },
  });
  fireEvent.click(screen.getByRole("button", { name: "AI에게 질문하기" }));
}

describe("AssistantHub conversation", () => {
  afterEach(() => {
    cleanup();
    clearAssistantRouteLabels();
    ask.mockReset();
    vi.mocked(listFestivals).mockReset();
    vi.mocked(getFestivalDetail).mockReset();
    push.mockReset();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
  });

  it("keeps previous turns on screen and continues with the same conversation", async () => {
    ask
      .mockResolvedValueOnce({
        text: "A병원과 B병원이 있어요.",
        conversation: { id: "cv_test01", accessToken: "token-1" },
      })
      .mockResolvedValueOnce({
        text: "그중 A병원이 가장 가까워요.",
        conversation: { id: "cv_test01", accessToken: "token-2" },
      });
    render(<AssistantHub />);

    submit("청계천의 빛 주변 응급실 알려줘");
    await screen.findByText("A병원과 B병원이 있어요.");
    expect(screen.getByRole("textbox", { name: "AI 질문 입력" })).toHaveValue("");

    submit("그중 가장 가까운 곳은 어디야?");
    await screen.findByText("그중 A병원이 가장 가까워요.");

    expect(screen.getByText("청계천의 빛 주변 응급실 알려줘")).toBeInTheDocument();
    expect(screen.getByText("A병원과 B병원이 있어요.")).toBeInTheDocument();
    expect(screen.getByText("그중 가장 가까운 곳은 어디야?")).toBeInTheDocument();
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
    expect(ask.mock.calls[1][3]).toEqual({ id: "cv_test01", accessToken: "token-1" });
  });

  it("restores a home conversation after opening another page and going back", async () => {
    window.history.replaceState(null, "", "/assistant?from=home");
    const conversation = { id: "cv_test01", accessToken: "fixture-token" };
    ask.mockResolvedValueOnce({ text: "청계천의 빛이 진행 중이에요.", conversation });
    const chat = render(<AssistantHub />);
    submit("이번 주 서울 축제 알려줘");
    await screen.findByText("청계천의 빛이 진행 중이에요.");
    const chatHistory = window.history.state;
    chat.unmount();

    window.history.pushState(null, "", "/festivals/fst_test01");
    window.history.back();
    await waitFor(() => expect(window.location.pathname).toBe("/assistant"));
    expect(window.history.state).toEqual(chatHistory);
    render(<AssistantHub />);
    expect(await screen.findByText("청계천의 빛이 진행 중이에요.")).toBeInTheDocument();
    expect(ask).toHaveBeenCalledOnce();

    ask.mockResolvedValueOnce({ text: "축제 상세에서 시간을 확인할 수 있어요.", conversation });
    submit("몇 시까지 열려?");
    await screen.findByText("축제 상세에서 시간을 확인할 수 있어요.");
    expect(ask.mock.calls[1][3]).toEqual(conversation);
  });

  it("scrolls the pending follow-up reply above the fixed composer", async () => {
    const scroll = vi.fn<(this: HTMLElement, options: ScrollIntoViewOptions) => void>();
    const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
    try {
      const answer = "서울에서 확인한 축제 추천입니다. ".repeat(60).trim();
      ask
        .mockResolvedValueOnce({ text: answer, conversation: { id: "cv_test01", accessToken: "token-1" } })
        .mockImplementationOnce(() => new Promise(() => {}));
      render(<AssistantHub />);
      submit("이번 주말 서울 축제 추천해줘");
      await screen.findByText(answer);
      scroll.mockClear();

      submit("그 축제는 토요일에 몇 시까지 해?");
      const pending = screen.getByRole("status");
      expect(pending).toHaveTextContent("답변을 준비하고 있어요");
      expect(screen.getByText("그 축제는 토요일에 몇 시까지 해?").compareDocumentPosition(pending))
        .toBe(Node.DOCUMENT_POSITION_FOLLOWING);
      expect(scroll).toHaveBeenCalledWith({ block: "end", behavior: "instant" });
      expect(scroll.mock.contexts.at(-1)).toContainElement(pending);
    } finally {
      if (original) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", original);
      else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
    }
  });
  it("opens the return form with a uniquely verified festival and no invented destination", async () => {
    vi.mocked(listFestivals).mockResolvedValue({
      items: [{ festival_id: "fst_haeundae", name: "해운대빛축제" }],
      total: 1, page: 1, page_size: 20,
    } as Awaited<ReturnType<typeof listFestivals>>);
    ask.mockResolvedValueOnce({ text: "축제 안내입니다.", conversation: { id: "cv_test01", accessToken: "fixture" } });
    render(<AssistantHub />);
    submit("해운대 빛축제 알려줘");
    const link = await screen.findByRole("link", { name: "귀가 보기" });
    expect(link).toHaveAttribute("href", "/routes/return?direction=return&festivalId=fst_haeundae");
    expect(push).not.toHaveBeenCalled();
  });

  it("fills the verified festival name for a text-only route answer", async () => {
    vi.mocked(getFestivalDetail).mockResolvedValueOnce({
      festival_id: "fst_test01", name: "청계천의 빛 축제",
    } as Awaited<ReturnType<typeof getFestivalDetail>>);
    ask.mockResolvedValueOnce({
      text: "경로를 찾았어요.",
      conversation: { id: "cv_test01", accessToken: "fixture" },
      route: { id: "rr_text01", token: "fixture" },
      routeFestivalId: "fst_test01",
      inferredDestination: "강남역",
    });
    render(<AssistantHub />);
    submit("청계천의 빛 축제에서 강남역까지 가는 경로 알려줘");
    await screen.findByText("경로를 찾았어요.");
    expect(getFestivalDetail).toHaveBeenCalledWith("fst_test01", expect.any(AbortSignal));
    fireEvent.click(screen.getByRole("link", { name: "귀가 보기" }));
    expect(readAssistantRouteLabels("rr_text01")).toEqual({
      routeId: "rr_text01", originName: "청계천의 빛 축제", destinationName: "강남역",
    });
  });

  it("opens a route lookup directly with the festival and destination inferred in chat", async () => {
    ask.mockResolvedValueOnce({
      text: "경로를 확인해 주세요.",
      conversation: { id: "cv_test01", accessToken: "fixture-token" },
      inferredDestination: "서울역",
      routeFestivalId: "fst_test01",
    });
    render(<AssistantHub />);
    submit("서울역까지 귀가 경로 알려줘");
    await screen.findByText("경로를 확인해 주세요.");
    fireEvent.click(screen.getByRole("link", { name: "귀가 보기" }));
    expect(push).toHaveBeenCalledOnce();
    const url = new URL(push.mock.calls[0][0], window.location.origin);
    expect(url.searchParams.get("festivalId")).toBe("fst_test01");
    expect(url.searchParams.get("assistantRequest")).toBeTruthy();
    const request = readAssistantReturn(url.searchParams.get("assistantRequest")!, "fst_test01");
    expect(window.sessionStorage.getItem("noldaga.assistant-return")).toBeNull();
    expect(request).toMatchObject({
      id: url.searchParams.get("assistantRequest"),
      festivalId: "fst_test01",
      destination: "서울역",
    });
    expect(url.href).not.toContain(encodeURIComponent("서울역"));
  });

});

vi.mock("@/features/routes/return/FestivalPicker", () => ({
  FestivalPicker: ({ onChange }: { onChange: (festival: { festival_id: string; name: string; venue_name: string; lat: number; lng: number }) => void }) =>
    <button onClick={() => onChange({ festival_id: "fst_test01", name: "선택 축제명", venue_name: "축제 광장", lat: 37, lng: 127 })}>선택용 축제</button>,
}));
it("hands off the selected festival and typed destination only for the returned route", async () => {
  ask.mockResolvedValueOnce({ text: "귀가 경로입니다.", conversation: { id: "cv_test01", accessToken: "fixture" },
    route: { id: "rr_test01", token: "fixture" }, routeFestivalId: "fst_test01" });
  render(<AssistantHub />);
  fireEvent.click(screen.getByRole("button", { name: /출발 축제와 목적지를 넣어/ }));
  fireEvent.click(screen.getByRole("button", { name: "선택용 축제" }));
  fireEvent.change(screen.getByRole("textbox", { name: "귀가 목적지" }), { target: { value: "강남역" } });
  submit("귀가 경로 알려줘");
  await screen.findByText("귀가 경로입니다.");
  const link = screen.getByRole("link", { name: "귀가 보기" });
  expect(link).toHaveAttribute("href", "/routes/return?id=rr_test01");
  fireEvent.click(link);
  expect(readAssistantRouteLabels("rr_test01")).toEqual({ routeId: "rr_test01", originName: "선택 축제명", destinationName: "강남역" });
  expect(readAssistantRouteLabels("rr_other")).toBeUndefined();
  cleanup(); clearAssistantRouteLabels(); ask.mockReset();
});
