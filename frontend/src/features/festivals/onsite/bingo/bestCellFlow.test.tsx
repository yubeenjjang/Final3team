import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { listFestivals, listRecommendedFestivals } from "../../explore/api";
import { closeBingo, getBingo, getBingoCard, setBingoCell, type BingoBoard, type BingoCard } from "./api";
import { bestCellTitle, loadBestCell, saveBestCell } from "./bestCell";
import { completedLines } from "./bingoLines";
import { BingoView } from "./BingoView";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));
vi.mock("../../detail/api", () => ({
  getFestivalDetail: vi.fn(async () => ({ name: "겨울 빛 축제", event_status: "ongoing" })),
}));
vi.mock("@/features/community/chats/api", () => ({ listChatRooms: vi.fn(async () => ({ items: [] })) }));
vi.mock("../../explore/api", () => ({ listRecommendedFestivals: vi.fn(), listFestivals: vi.fn() }));
vi.mock("./api", () => ({
  closeBingo: vi.fn(), createBingo: vi.fn(), getBingo: vi.fn(), getBingoCard: vi.fn(), setBingoCell: vi.fn(),
}));

const BOARD = "bgb_000000000001";
const LABELS = [
  "대표 먹거리 먹기", "메인 무대 공연 보기", "포토존에서 사진", "체험 프로그램 참여", "축제 도착",
  "야경 명소 찾기", "기념품 거리 둘러보기", "따뜻한 음료 한 잔", "거리 공연 한 곡 끝까지 듣기",
];
const ALL = [0, 1, 2, 3, 4, 5, 6, 7, 8];

function boardWith(marked: number[], patch: Partial<BingoBoard> = {}): BingoBoard {
  return {
    board_id: BOARD, festival_id: "fst_000001", room_id: null, source: "template", status: "active", is_owner: true,
    cells: LABELS.map((label, no) => ({
      no, kind: "종류", label, marked: marked.includes(no), marked_by_me: true, marked_by_name: "나",
    })),
    done: marked.length, lines: completedLines(new Set(marked)), ...patch,
  };
}

const fullCard: BingoCard = {
  board_id: BOARD, festival_id: "fst_000001", festival_name: "겨울 빛 축제", date: "2026.12.20",
  done: 9, lines: 8, people: 1, phrase: "빈칸 하나 없이 꽉 채운 하루.", closed: true,
};
const festival = (id: string, name: string) => ({
  festival_id: id, name, start_date: "2026-12-24", end_date: "2026-12-26",
});

const open = () => render(<BingoView festivalId="fst_000001" boardId={BOARD} />);
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  vi.mocked(closeBingo).mockResolvedValue(boardWith(ALL, { status: "closed" }));
  vi.mocked(getBingoCard).mockResolvedValue(fullCard);
  vi.mocked(listRecommendedFestivals).mockResolvedValue(
    { items: [festival("fst_000001", "겨울 빛 축제"), festival("fst_000002", "눈꽃 축제")] } as never);
  vi.mocked(listFestivals).mockResolvedValue({ items: [festival("fst_000003", "등불 축제")] } as never);
});

describe("빙고 첫 줄 축하", () => {
  it("첫 줄이 생길 때만 축하하고, 둘째 줄에는 띄우지 않는다", async () => {
    vi.mocked(getBingo).mockResolvedValue(boardWith([0, 1, 4]));
    open();
    await screen.findByRole("group", { name: "빙고판" });

    vi.mocked(setBingoCell).mockResolvedValueOnce(boardWith([0, 1, 2, 4]));
    click("포토존에서 사진");
    expect(await screen.findByText("첫 줄 완성!")).toBeInTheDocument();
    click("계속 채우기");
    expect(screen.queryByText("첫 줄 완성!")).not.toBeInTheDocument();

    vi.mocked(setBingoCell).mockResolvedValueOnce(boardWith([0, 1, 2, 4, 7]));
    click("따뜻한 음료 한 잔");
    await screen.findByText("2줄");
    expect(screen.queryByText("첫 줄 완성!")).not.toBeInTheDocument();
  });
});

describe("최고의 한 칸 뽑기", () => {
  it("9칸을 채워도 카드를 만들기 전에는 판을 닫지 않고, 고른 칸으로 카드 제목을 정한다", async () => {
    vi.mocked(getBingo).mockResolvedValue(boardWith(ALL));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "최고의 한 칸 뽑기" }));
    expect(closeBingo).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "이 칸으로 카드 만들기" })).toBeDisabled();

    click("거리 공연 한 곡 끝까지 듣기");
    expect(screen.getByText("노래 한 곡에 발이 묶인 날")).toBeInTheDocument();
    click("이 칸으로 카드 만들기");

    expect(await screen.findByRole("heading", { name: "노래 한 곡에 발이 묶인 날" })).toBeInTheDocument();
    expect(closeBingo).toHaveBeenCalledTimes(1);
    expect(loadBestCell(BOARD)).toBe(8);
    expect(await screen.findByText("눈꽃 축제")).toBeInTheDocument();
    expect(listFestivals).not.toHaveBeenCalled();

    click("‹ 다시 고르기");
    click("축제 도착");
    click("이 칸으로 카드 만들기");
    expect(await screen.findByRole("heading", { name: "오길 참 잘한 날" })).toBeInTheDocument();
    expect(closeBingo).toHaveBeenCalledTimes(1);
  });

  it("고르지 않으면 서버 문구를 쓰고, 추천이 없으면 곧 열릴 축제를 보여 준다", async () => {
    vi.mocked(getBingo).mockResolvedValue(boardWith(ALL));
    vi.mocked(listRecommendedFestivals).mockResolvedValue({ items: [] } as never);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "최고의 한 칸 뽑기" }));
    click("고르지 않고 카드 보기");
    expect(await screen.findByRole("heading", { name: "빈칸 하나 없이 꽉 채운 하루." })).toBeInTheDocument();
    expect(loadBestCell(BOARD)).toBeNull();
    expect(await screen.findByText("등불 축제")).toBeInTheDocument();
  });

  it("마무리에 실패하면 고르는 화면에 남고 저장하지 않는다", async () => {
    vi.mocked(getBingo).mockResolvedValue(boardWith(ALL));
    vi.mocked(closeBingo).mockRejectedValue(new Error("끊김"));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "최고의 한 칸 뽑기" }));
    click("축제 도착");
    click("이 칸으로 카드 만들기");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "이 칸으로 카드 만들기" })).toBeInTheDocument();
    expect(loadBestCell(BOARD)).toBeUndefined();
  });

  it("마감된 완주 판은 고른 기기에서는 카드, 다른 기기에서는 고르기부터 연다", async () => {
    vi.mocked(getBingo).mockResolvedValue(boardWith(ALL, { status: "closed" }));
    const other = open();
    expect(await screen.findByRole("button", { name: "이 칸으로 카드 만들기" })).toBeInTheDocument();
    other.unmount();

    saveBestCell(BOARD, 0);
    open();
    expect(await screen.findByRole("heading", { name: "먹으러 왔다가 반한 날" })).toBeInTheDocument();
  });

  it("동행 판에서 만들지 않은 사람은 판을 닫지 않고 카드를 본다", async () => {
    vi.mocked(getBingo).mockResolvedValue(boardWith(ALL, { is_owner: false, room_id: "crm_000000000001" }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "최고의 한 칸 뽑기" }));
    click("축제 도착");
    click("이 칸으로 카드 만들기");
    await waitFor(() => expect(screen.getByRole("heading", { name: "오길 참 잘한 날" })).toBeInTheDocument());
    expect(closeBingo).not.toHaveBeenCalled();
  });
});

describe("고른 칸 보관", () => {
  it("30일이 지난 기록과 깨진 값은 쓰지 않는다", () => {
    saveBestCell("bgb_old", 3, 0);
    expect(loadBestCell("bgb_old", 31 * 24 * 60 * 60 * 1000)).toBeUndefined();
    window.localStorage.setItem("noldaga-bingo-best", "깨진 값");
    expect(loadBestCell(BOARD)).toBeUndefined();
    window.localStorage.setItem("noldaga-bingo-best", JSON.stringify({ [BOARD]: { cell: 99, at: Date.now() } }));
    expect(loadBestCell(BOARD)).toBeUndefined();
  });

  it("모르는 미션은 미션 이름으로 제목을 만든다", () => {
    expect(bestCellTitle({ label: "등불 띄우기" })).toContain("등불 띄우기");
  });
});
