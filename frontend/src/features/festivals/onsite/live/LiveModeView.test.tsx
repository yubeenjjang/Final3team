import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { listChatRooms } from "@/features/community/chats/api";
import { ApiError } from "@/lib/api/client";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getFestivalCrowd, getFestivalWeather } from "../../live-info/api";
import { getMyBingo, type BingoBoard } from "../bingo/api";
import { LiveModeView } from "./LiveModeView";

vi.mock("../../detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("../../live-info/api", () => ({ getFestivalCrowd: vi.fn(), getFestivalWeather: vi.fn() }));
vi.mock("@/features/community/chats/api", () => ({ listChatRooms: vi.fn() }));
vi.mock("../bingo/api", () => ({ getMyBingo: vi.fn() }));

const FESTIVAL = "fst_000001";
const NAME = "광안리 드론쇼";

function festival(status: string): FestivalDetail {
  return { festival_id: FESTIVAL, name: NAME, event_status: status } as unknown as FestivalDetail;
}

const marked = (nos: number[]) =>
  Array.from({ length: 9 }, (_, no) => ({ no, kind: "먹거리", label: `미션 ${no}`, marked: nos.includes(no), marked_by_me: false, marked_by_name: null }));

function board(overrides: Partial<BingoBoard> = {}): BingoBoard {
  return {
    board_id: "bgb_000000000001", festival_id: FESTIVAL, room_id: "crm_000000000001", source: "template",
    status: "active", is_owner: true, can_reopen: true, cells: marked([0, 1, 2, 4, 7]), done: 5, lines: 1, ...overrides,
  };
}

describe("현장 모드", () => {
  beforeEach(() => {
    vi.mocked(getFestivalDetail).mockResolvedValue(festival("ongoing"));
    vi.mocked(getMyBingo).mockResolvedValue({ boards: [board()] });
    vi.mocked(listChatRooms).mockResolvedValue({
      items: [
        { room_id: "crm_other", my_status: "joined", status: "active", festival_name: "다른 축제", unread_count: 9 },
        { room_id: "crm_000000000001", my_status: "joined", status: "active", festival_name: NAME, unread_count: 3 },
      ],
    } as unknown as Awaited<ReturnType<typeof listChatRooms>>);
    vi.mocked(getFestivalCrowd).mockResolvedValue({ areas: [{ congest_level: "보통", congest_color: "yellow" }] } as never);
    vi.mocked(getFestivalWeather).mockResolvedValue({ data: { temperature_c: 3.4, precipitation_type: "none" } } as never);
  });

  it("빙고 이어하기·전광판·동행방·현장 정보·안심 귀가를 한 화면에 모은다", async () => {
    render(<LiveModeView festivalId={FESTIVAL} />);
    const bingo = await screen.findByRole("link", { name: /축제 빙고 이어하기/ });
    expect(bingo).toHaveTextContent("1줄 완성 · 5/9칸 · 동행과 같은 판");
    expect(bingo).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo?board=bgb_000000000001`);
    expect(screen.getByRole("link", { name: /전광판/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}/board`);
    expect(screen.queryByRole("link", { name: /네컷/ })).toBeNull(); // 빙고 9칸을 채워야 열린다
    await waitFor(() => expect(screen.getByRole("link", { name: /동행 채팅방/ })).toHaveAttribute("href", "/chats/crm_000000000001"));
    expect(screen.getByRole("link", { name: /동행 채팅방/ })).toHaveTextContent("새 메시지 3");
    await waitFor(() => expect(screen.getByRole("link", { name: /주변 혼잡/ })).toHaveTextContent("보통"));
    expect(screen.getByRole("link", { name: /날씨/ })).toHaveTextContent("3°");
    expect(screen.getByRole("link", { name: /주변 혼잡/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}#live-info`);
    expect(screen.getByRole("link", { name: /날씨/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}#live-weather`);
    expect(screen.getByRole("link", { name: /화장실/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}#nearby`);
    expect(screen.getByRole("link", { name: /귀가 경로 보기/ }))
      .toHaveAttribute("href", `/routes/return?direction=return&festivalId=${FESTIVAL}`);
  });

  it("오래된 혼잡 정보에는 현재 혼잡 등급을 표시하지 않는다", async () => {
    vi.mocked(getFestivalCrowd).mockResolvedValueOnce({
      status: "ok", areas: [],
      nearby_areas: [{ status: "stale", data: { congest_level: "붐빔", congest_color: "red" } }],
    } as never);
    render(<LiveModeView festivalId={FESTIVAL} />);
    await waitFor(() => {
      const chip = screen.getByRole("link", { name: /주변 혼잡/ });
      expect(chip).toHaveTextContent("정보가 오래됐어요");
      expect(chip).not.toHaveTextContent("붐빔");
    });
  });

  it("판이 없으면 시작, 로그인 전이면 로그인 안내", async () => {
    vi.mocked(getMyBingo).mockResolvedValueOnce({ boards: [] });
    const { unmount } = render(<LiveModeView festivalId={FESTIVAL} />);
    expect(await screen.findByRole("link", { name: /축제 빙고 시작/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo`);
    unmount();

    vi.mocked(getMyBingo).mockRejectedValueOnce(
      new ApiError({ status: 401, code: "UNAUTHORIZED", message: "로그인", requestId: "req_test", retryable: false }));
    render(<LiveModeView festivalId={FESTIVAL} />);
    expect(await screen.findByText("로그인하면 미션 9칸을 채울 수 있어요")).toBeInTheDocument();
  });

  it.each([
    ["active", "빙고판 보기"],
    ["closed", "오늘의 카드 보기"],
  ] as const)("9칸을 채우면 숨은 네컷으로 잇고 판으로 가는 길도 남긴다 (%s)", async (status, label) => {
    vi.mocked(getMyBingo).mockResolvedValueOnce({ boards: [board({ status, cells: marked([0, 1, 2, 3, 4, 5, 6, 7, 8]), done: 9, lines: 8 })] });
    render(<LiveModeView festivalId={FESTIVAL} />);
    expect(await screen.findByRole("link", { name: /숨은 네컷이 열렸어요/ }))
      .toHaveAttribute("href", `/festivals/${FESTIVAL}/frame?board=bgb_000000000001`);
    expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo?board=bgb_000000000001`);
  });

  it("이 축제의 동행 방이 없으면 채팅방 타일을 숨긴다", async () => {
    vi.mocked(listChatRooms).mockResolvedValueOnce({ items: [] } as unknown as Awaited<ReturnType<typeof listChatRooms>>);
    render(<LiveModeView festivalId={FESTIVAL} />);
    await screen.findByRole("link", { name: /축제 빙고 이어하기/ });
    expect(screen.queryByRole("link", { name: /동행 채팅방/ })).toBeNull();
  });

  it("진행 중이 아닌 축제는 열지 않고 다른 API도 부르지 않는다", async () => {
    vi.mocked(getFestivalDetail).mockResolvedValueOnce(festival("upcoming"));
    vi.mocked(getMyBingo).mockClear();
    render(<LiveModeView festivalId={FESTIVAL} />);
    expect(await screen.findByText("현장 모드는 축제가 진행 중일 때만 열려요.")).toBeInTheDocument();
    expect(getMyBingo).not.toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: /귀가 경로 보기/ })).toBeNull();
  });
});
