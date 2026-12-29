import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiGet } from "@/lib/api/client";
import { AssistantAnswerContent, cleanAnswer } from "./AssistantAnswerContent";
vi.mock("@/lib/api/client", () => ({ apiGet: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const weather = "2026년 12월 29일 청계천의 빛 축제 날씨는 다음과 같습니다:\n\n- 현재 기온: 0.6도\n- 강수량: 없음\n- 예보:\n  - 12시: 1.0도, 강수 없음\n  - 21시: -1.0도, 강수 없음\n\n따뜻하게 입고 가세요.";
const festivals = "이번 주말 축제입니다.\n\n1. 전시 - 빛\n- 기간: 2026-11-07 ~ 2027-02-28\n- 장소: 서울전시관\n-\n";
it("shows a compact weather summary with a collapsed native forecast table", () => {
  render(<AssistantAnswerContent text={weather} />);
  expect(screen.getByText("현재 기온: 0.6도")).toBeVisible();
  const details = screen.getByText("시간별 예보 보기").closest("details")!;
  expect(details.open).toBe(false);
  fireEvent.click(screen.getByText("시간별 예보 보기"));
  expect(details.open).toBe(true);
  const table = within(screen.getByRole("table"));
  expect(table.getByText("-1.0℃")).toBeVisible();
  expect(table.getAllByRole("row")).toHaveLength(3);
  expect(screen.getByText("따뜻하게 입고 가세요.")).toBeVisible();
  fireEvent.click(screen.getByText("시간별 예보 접기"));
  expect(details.open).toBe(false);
});
it("keeps nonmatching weather text and source timestamps without inventing forecasts", () => {
  const text = "현재 축제 장소는 0.6°C예요. 강수 관측 없음. 관측 시각 2026-12-29T12:00:00+09:00.";
  render(<AssistantAnswerContent text={text} />);
  expect(screen.getByText(text, { normalizer: value => value })).toBeInTheDocument();
  expect(screen.queryByText("시간별 예보 보기")).toBeNull();
});
it("removes only standalone empty list markers", () => {
  expect(cleanAnswer("-\n*\n•\n전시 - 빛\n-1.0도\n- 주의: 미끄러움")).toBe("전시 - 빛\n-1.0도\n- 주의: 미끄러움");
});
it("renders festival cards with a verified internal detail link", async () => {
  vi.mocked(apiGet).mockResolvedValue({ items: [{ name: "전시 - 빛", festival_id: "fst_123456", start_date: "2026-11-07", end_date: "2027-02-28" }] });
  render(<AssistantAnswerContent text={festivals} />);
  expect(screen.getByRole("heading", { name: "전시 - 빛" })).toBeInTheDocument();
  expect(await screen.findByRole("link", { name: "전시 - 빛 축제 상세 보기" })).toHaveAttribute("href", "/festivals/fst_123456");
  expect(screen.queryByText("-", { exact: true })).toBeNull();
});
it.each([
  [],
  [{ name: "전시 - 빛", festival_id: "fst_123456", start_date: "2025-11-07", end_date: "2026-02-28" }],
  [{ name: "다른 축제", festival_id: "fst_123456", start_date: "2026-11-07", end_date: "2027-02-28" }],
  [{ name: "전시 - 빛", festival_id: "javascript:bad" }],
  [{ name: "전시 - 빛", festival_id: "fst_123456", start_date: "2026-11-07", end_date: "2027-02-28" }, { name: "전시 - 빛", festival_id: "fst_654321", start_date: "2026-11-07", end_date: "2027-02-28" }],
].map(items => ({ items })))("does not link an unverified or ambiguous festival", async ({ items }) => {
  vi.mocked(apiGet).mockResolvedValue({ items });
  render(<AssistantAnswerContent text={festivals} />);
  await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("link")).toBeNull();
});
it("keeps the answer when festival verification fails", async () => {
  vi.mocked(apiGet).mockRejectedValue(new Error("unavailable"));
  render(<AssistantAnswerContent text={festivals} />);
  await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(1));
  expect(screen.getByText("장소: 서울전시관")).toBeInTheDocument();
  expect(screen.queryByRole("link")).toBeNull();
});
it("preserves ordinary RAG and safety answers as text without generating links", () => {
  const text = "안전한 건물로 대피하세요.\n출처: 공식 안내\n1. 입구를 확인하세요.\n2. 계단을 주의하세요.";
  render(<AssistantAnswerContent text={text} />);
  expect(screen.getByText(text, { normalizer: value => value })).toBeInTheDocument();
  expect(apiGet).not.toHaveBeenCalled();
});

it("does not reuse a verified link after the same named festival changes edition", async () => {
  vi.mocked(apiGet).mockResolvedValueOnce({ items: [{ name: "전시 - 빛", festival_id: "fst_123456", start_date: "2026-11-07", end_date: "2027-02-28" }] })
    .mockResolvedValueOnce({ items: [] });
  const view = render(<AssistantAnswerContent text={festivals} />);
  await screen.findByRole("link");
  view.rerender(<AssistantAnswerContent text={festivals.replace("2026-11-07", "2025-11-07")} />);
  expect(screen.queryByRole("link")).toBeNull();
  await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(2));
});

it.each([
  { name: "two festivals", text: weather + "\n\n서울빛초롱축제 날씨\n- 현재 기온: 2도\n- 12시: 3도, 강수 없음" },
  { name: "two ISO dates", text: weather + "\n2026-12-30 예보\n- 13시: 3도, 강수 없음" },
  { name: "two Korean dates", text: weather + "\n12월 30일 예보\n- 13시: 3도, 강수 없음" },
  { name: "two slash dates", text: weather.replace("2026년 12월 29일", "12/29") + "\n12/30 예보\n- 13시: 3도, 강수 없음" },
  { name: "today and tomorrow", text: weather + "\n오늘과 내일 예보\n- 13시: 3도, 강수 없음" },
  { name: "unlabelled repeated hour", text: weather + "\n다른 장소 날씨\n- 12시: 3도, 강수 없음" },
])("keeps ambiguous weather in original order: $name", ({ text }) => {
  const { container } = render(<AssistantAnswerContent text={text} />);
  expect(container.textContent).toBe(cleanAnswer(text));
  expect(screen.queryByRole("table")).toBeNull();
  expect(container.querySelector("details")).toBeNull();
  expect(apiGet).not.toHaveBeenCalled();
});
it("does not reject the same date repeated in ISO and Korean formats", () => {
  render(<AssistantAnswerContent text={weather + "\n관측일: 2026-12-29"} />);
  expect(screen.getByText("시간별 예보 보기")).toBeInTheDocument();
});

it.each([
  { name: "tomorrow heading", middle: "내일 예보:", first: 12, second: 13 },
  { name: "weekday heading", middle: "수요일 예보:", first: 12, second: 13 },
  { name: "midnight rollover", middle: "", first: 21, second: 0 },
  { name: "descending hours", middle: "", first: 18, second: 12 },
  { name: "repeated hour", middle: "", first: 12, second: 12 },
  { name: "intervening note", middle: "다른 관측 구간입니다.", first: 12, second: 13 },
])("does not merge discontinuous forecast rows: $name", ({ middle, first, second }) => {
  const text = `축제 날씨\n현재 기온: 1도\n예보:\n- ${first}시: 1도, 강수 없음\n${middle}\n- ${second}시: 2도, 강수 없음`;
  const { container } = render(<AssistantAnswerContent text={text} />);
  expect(container.textContent).toBe(text);
  expect(container.querySelector("details, table")).toBeNull();
});
it("keeps festival cards mentioning weather even with several festival dates", async () => {
  vi.mocked(apiGet).mockResolvedValue({ items: [] });
  render(<AssistantAnswerContent text={festivals + "날씨는 방문 전에 확인해 주세요."} />);
  expect(screen.getByRole("region", { name: "추천 축제 목록" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "전시 - 빛" })).toBeInTheDocument();
  await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(1));
});
