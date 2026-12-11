import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import { OnsiteShortcuts } from "./OnsiteShortcuts";
import { getMyBingo, type BingoBoard } from "./bingo/api";

vi.mock("./bingo/api", () => ({ getMyBingo: vi.fn() }));

const FESTIVAL = "fst_000001";
const BOARD = "bgb_000000000001";

function board(overrides: Partial<BingoBoard> = {}): BingoBoard {
  return {
    board_id: BOARD, festival_id: FESTIVAL, room_id: null, source: "template", status: "active",
    is_owner: true, cells: [], done: 5, lines: 1, ...overrides,
  };
}

const bingoLink = () => screen.getByRole("link", { name: /축제 빙고/ });

describe("상세 맨 위 현장 바로가기 줄", () => {
  afterEach(() => vi.mocked(getMyBingo).mockReset());

  it("하던 판이 없으면 세 기능과 현장 모드로 바로 가는 링크를 보여 준다", async () => {
    vi.mocked(getMyBingo).mockResolvedValue({ boards: [] });
    render(<OnsiteShortcuts festivalId={FESTIVAL} />);
    await waitFor(() => expect(getMyBingo).toHaveBeenCalled());
    expect(bingoLink()).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo`);
    expect(bingoLink()).toHaveTextContent("미션 9칸 시작");
    expect(screen.getByRole("link", { name: /응원봉/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}/glow`);
    expect(screen.getByRole("link", { name: /포토 프레임/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}/glow`);
    expect(screen.getByRole("link", { name: /현장 모드 열기/ })).toHaveAttribute("href", `/festivals/${FESTIVAL}/live`);
  });

  it("하던 판이 있으면 진행 상황과 함께 그 판으로 바로 연다", async () => {
    vi.mocked(getMyBingo).mockResolvedValue({ boards: [board()] });
    render(<OnsiteShortcuts festivalId={FESTIVAL} />);
    await waitFor(() => expect(bingoLink()).toHaveTextContent("5/9 · 이어하기"));
    expect(bingoLink()).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo?board=${BOARD}`);
  });

  it("마무리한 판이면 오늘의 카드로 안내한다", async () => {
    vi.mocked(getMyBingo).mockResolvedValue({ boards: [board({ status: "closed" })] });
    render(<OnsiteShortcuts festivalId={FESTIVAL} />);
    await waitFor(() => expect(bingoLink()).toHaveTextContent("오늘의 카드 보기"));
  });

  it("로그인 전(401)이면 시작 링크 그대로 둔다", async () => {
    vi.mocked(getMyBingo).mockRejectedValue(
      new ApiError({ status: 401, code: "UNAUTHORIZED", message: "로그인", requestId: "req_test", retryable: false }));
    render(<OnsiteShortcuts festivalId={FESTIVAL} />);
    await waitFor(() => expect(getMyBingo).toHaveBeenCalled());
    expect(bingoLink()).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo`);
  });
});
