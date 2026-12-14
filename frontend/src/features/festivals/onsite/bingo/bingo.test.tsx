import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BINGO_LINES, cellsInCompletedLines, completedLines, returnRouteHref } from "./bingoLines";
import { FestivalDayCard } from "./FestivalDayCard";

describe("빙고 줄 판정 (서버와 같은 8줄)", () => {
  it("A-5 줄 없음 · 한 줄 · 전부", () => {
    expect(completedLines(new Set([4]))).toBe(0);
    for (const line of BINGO_LINES) expect(completedLines(new Set(line))).toBe(1);
    expect(completedLines(new Set([0, 1, 2, 3, 4, 5, 6, 7, 8]))).toBe(8);
    expect(completedLines(new Set([0, 1, 2, 4, 6]))).toBe(2);
  });

  it("완성된 줄의 칸만 강조한다", () => {
    expect([...cellsInCompletedLines(new Set([0, 1, 2, 5]))].sort()).toEqual([0, 1, 2]);
  });
});

describe("오늘의 축제 카드", () => {
  it("A-10 귀가 경로는 귀가 방향으로 연다", () => {
    expect(returnRouteHref("fst_000001")).toBe("/routes/return?festivalId=fst_000001&direction=return");
  });

  it("카드 숫자와 귀가 버튼을 보여 준다", () => {
    render(
      <FestivalDayCard
        card={{
          board_id: "bgb_000000000001", festival_id: "fst_000001", festival_name: "광화문 겨울빛 축제",
          date: "2026.12.11", done: 5, lines: 2, people: 3, phrase: "한 줄을 완성할 만큼 부지런히 즐긴 날.", closed: true,
        }}
      />,
    );
    expect(screen.getByText("광화문 겨울빛 축제")).toBeInTheDocument();
    expect(screen.getByText("5/9")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "귀가 경로 보기" })).toHaveAttribute(
      "href", "/routes/return?festivalId=fst_000001&direction=return",
    );
  });
});
