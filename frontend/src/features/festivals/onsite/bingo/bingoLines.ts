/** 줄 판정(표시용). 정답은 서버(services/bingo_rules.py)이고 같은 8줄을 쓴다. */
export const BINGO_LINES = [
  [0, 1, 2], [3, 4, 5], [6, 7, 8],
  [0, 3, 6], [1, 4, 7], [2, 5, 8],
  [0, 4, 8], [2, 4, 6],
] as const;

export const CENTER_CELL = 4;

/** 완성된 줄에 들어간 칸 번호들(완성 칸 강조용). */
export function cellsInCompletedLines(marked: ReadonlySet<number>): Set<number> {
  const result = new Set<number>();
  for (const line of BINGO_LINES) {
    if (line.every((cell) => marked.has(cell))) line.forEach((cell) => result.add(cell));
  }
  return result;
}

export function completedLines(marked: ReadonlySet<number>): number {
  return BINGO_LINES.filter((line) => line.every((cell) => marked.has(cell))).length;
}

/** 오늘의 축제 카드 → 귀가 경로 화면 주소. direction=return이 없으면 "가는 길"이 열린다. */
export function returnRouteHref(festivalId: string): string {
  return `/routes/return?festivalId=${encodeURIComponent(festivalId)}&direction=return`;
}

/** 9칸을 채운 판으로 여는 숨은 네컷. */
export function fourCutHref(festivalId: string, boardId: string): string {
  return `/festivals/${encodeURIComponent(festivalId)}/frame?board=${encodeURIComponent(boardId)}`;
}
