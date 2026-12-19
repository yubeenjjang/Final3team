import type { BingoCell } from "./api";

/** 9칸을 다 채운 사람이 고른 "오늘의 최고 한 칸". 서버로 보내지 않고 이 기기에만 둔다. */
const STORAGE_KEY = "noldaga-bingo-best";
/** 서버의 빙고 기록(축제가 끝나고 30일 뒤 삭제)보다 훨씬 오래 남지 않게 지운다. */
const KEEP_MS = 30 * 24 * 60 * 60 * 1000;

/** 미션 문구는 서버(services/bingo_rules.py)의 공통 미션과 같다. */
const TITLE_BY_LABEL: Record<string, string> = {
  "축제 도착": "오길 참 잘한 날",
  "대표 먹거리 먹기": "먹으러 왔다가 반한 날",
  "처음 먹어 보는 간식 도전": "새로운 맛을 만난 날",
  "따뜻한 음료 한 잔": "따뜻한 한 잔이 남은 날",
  "메인 무대 공연 보기": "무대 앞에서 시간이 멈춘 날",
  "거리 공연 한 곡 끝까지 듣기": "노래 한 곡에 발이 묶인 날",
  "포토존에서 사진": "사진 한 장에 다 담긴 날",
  "축제 간판과 셀카": "왔다 간 티를 제대로 낸 날",
  "체험 프로그램 참여": "손으로 직접 즐긴 날",
  "만들기 부스 해 보기": "내 손으로 하나 만들어 온 날",
  "처음 보는 부스 가 보기": "낯선 부스에 빠져든 날",
  "야경 명소 찾기": "밤 풍경에 마음 뺏긴 날",
  "인기 부스 먼저 찾기": "인기 부스를 알아본 날",
  "기념품 거리 둘러보기": "구경만 하려다 빠져든 날",
  "축제 안내 지도 찾기": "지도 한 장 들고 누빈 날",
  "동행 단체 사진": "다 같이 한 장에 담긴 날",
  "동행과 같은 메뉴 나눠 먹기": "나눠 먹어서 더 맛있던 날",
};

/** 고른 칸에 맞는 카드 제목. 모르는 미션(축제별 미션 등)은 미션 이름을 그대로 쓴다. */
export function bestCellTitle(cell: Pick<BingoCell, "label">): string {
  return TITLE_BY_LABEL[cell.label] ?? `'${cell.label}'이 최고였던 날`;
}

/** cell이 null이면 "고르지 않고 카드 보기"를 누른 것이다. */
interface SavedChoice {
  cell: number | null;
  at: number;
}

function isChoice(value: unknown): value is SavedChoice {
  if (typeof value !== "object" || value === null) return false;
  const { cell, at } = value as Partial<SavedChoice>;
  const validCell = cell === null || (Number.isInteger(cell) && cell! >= 0 && cell! <= 8);
  return validCell && typeof at === "number";
}

function readAll(now: number): Record<string, SavedChoice> {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}");
    if (typeof parsed !== "object" || parsed === null) return {};
    return Object.fromEntries(
      Object.entries(parsed).filter(([, value]) => isChoice(value) && now - value.at < KEEP_MS),
    );
  } catch {
    return {};
  }
}

/** 칸 번호, 고르지 않기로 했으면 null, 아직 정하지 않았으면 undefined. */
export function loadBestCell(boardId: string, now = Date.now()): number | null | undefined {
  return readAll(now)[boardId]?.cell;
}

export function saveBestCell(boardId: string, cell: number | null, now = Date.now()): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...readAll(now), [boardId]: { cell, at: now } }));
  } catch {
    // 저장이 막힌 브라우저에서도 이번 카드는 볼 수 있다.
  }
}

/** 9칸이 깨지면 예전에 고른 칸을 잊는다(잘못 체크한 칸이 남지 않게). */
export function clearBestCell(boardId: string, now = Date.now()): void {
  try {
    const all = readAll(now);
    if (!(boardId in all)) return;
    delete all[boardId];
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(all));
  } catch {
    // 저장이 막힌 브라우저에는 지울 기록도 없다.
  }
}
