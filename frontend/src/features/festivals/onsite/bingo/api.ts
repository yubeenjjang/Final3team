import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api/client";

export interface BingoCell {
  no: number;
  kind: string;
  label: string;
  marked: boolean;
  marked_by_me: boolean;
  marked_by_name: string | null;
}

export interface BingoBoard {
  board_id: string;
  festival_id: string;
  room_id: string | null;
  source: "template" | "ai";
  status: "active" | "closed";
  is_owner: boolean;
  /** 내가 오늘 만든 판. 마무리해도 오늘 안에는 다시 열 수 있다. */
  can_reopen: boolean;
  cells: BingoCell[];
  done: number;
  lines: number;
}

export interface BingoCard {
  board_id: string;
  festival_id: string;
  festival_name: string;
  date: string;
  done: number;
  lines: number;
  people: number;
  phrase: string;
  closed: boolean;
}

const board = (id: string) => `/bingo/${encodeURIComponent(id)}`;

/** A86 판 만들기(진행 중인 판이 있으면 그 판). */
export function createBingo(festivalId: string, roomId?: string | null): Promise<BingoBoard> {
  return apiPost<BingoBoard>(`/festivals/${encodeURIComponent(festivalId)}/bingo`, roomId ? { room_id: roomId } : {});
}

/** A87 */
export function getBingo(boardId: string, signal?: AbortSignal): Promise<BingoBoard> {
  return apiGet<BingoBoard>(board(boardId), { signal });
}

/** A88 */
export function setBingoCell(boardId: string, cellNo: number, marked: boolean): Promise<BingoBoard> {
  const path = `${board(boardId)}/cells/${cellNo}`;
  return marked ? apiPut<BingoBoard>(path, {}) : apiDelete<BingoBoard>(path);
}

/** A89 */
export function closeBingo(boardId: string): Promise<BingoBoard> {
  return apiPost<BingoBoard>(`${board(boardId)}/close`, {});
}

/** A112 마무리 취소. 체크는 그대로 남아 있다. */
export function reopenBingo(boardId: string): Promise<BingoBoard> {
  return apiPost<BingoBoard>(`${board(boardId)}/reopen`, {});
}

export function getBingoCard(boardId: string, signal?: AbortSignal): Promise<BingoCard> {
  return apiGet<BingoCard>(`${board(boardId)}/card`, { signal });
}

/** A91 이 축제에서 내가 볼 수 있는 판(진행 중 먼저, 그다음 오늘 만든 판). */
export function getMyBingo(festivalId: string, signal?: AbortSignal): Promise<{ boards: BingoBoard[] }> {
  return apiGet<{ boards: BingoBoard[] }>(`/festivals/${encodeURIComponent(festivalId)}/bingo/mine`, { signal });
}
