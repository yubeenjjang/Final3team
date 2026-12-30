/**
 * 네컷 프레임. 그림은 모두 직접 그린 것(public/frames)이다.
 * 축제 포스터는 쓰지 않는다. 관광공사 이미지는 변경 금지(Type3)라 자르거나 사진과 합쳐 저장할 수 없다.
 */
export type FrameThemeId = "winter" | "lantern" | "food" | "firework";

export interface FrameTheme {
  id: FrameThemeId;
  name: string;
  /** 고르기 버튼의 색 점 */
  swatch: string;
  /** 축제 이름이 놓이는 아래쪽 바탕색. 로고 색도 여기에 맞춘다. */
  footer: string;
  ink: string;
  /** 사진 뒤에 까는 그림과 사진 위에 얹는 그림 */
  back: string;
  front: string;
}

const art = (id: FrameThemeId) => ({ back: `/frames/${id}-back.svg`, front: `/frames/${id}-front.svg` });

export const FRAME_THEMES: readonly FrameTheme[] = [
  { id: "winter", name: "겨울 마켓", swatch: "#14463A", footer: "#FFF6E9", ink: "#14463A", ...art("winter") },
  { id: "lantern", name: "빛·등불", swatch: "#1C1D52", footer: "#27307F", ink: "#FFFFFF", ...art("lantern") },
  { id: "food", name: "먹거리", swatch: "#F7B733", footer: "#FFF6E9", ink: "#5A2A12", ...art("food") },
  { id: "firework", name: "공연·불꽃", swatch: "#F74F85", footer: "#2B1030", ink: "#FFFFFF", ...art("firework") },
];

/** 위에서부터 먼저 맞는 것을 쓴다. "빛고을"(광주)은 빛 축제가 아니다. */
const KEYWORDS: readonly (readonly [RegExp, FrameThemeId])[] = [
  [/불꽃|드론|레이저|공연|콘서트|음악|뮤직|재즈|록페|댄스/, "firework"],
  [/오뎅|어묵|먹거리|음식|미식|푸드|맛|빵|떡|김치|라면|치킨|맥주|막걸리|와인|커피|딸기|사과|포도|토마토|한우|새우|대하|꽃게/, "food"],
  [/빛(?!고을)|등불|연등|유등|초롱|라이트|루미나리에|야경/, "lantern"],
  [/크리스마스|산타|겨울|윈터|눈꽃|얼음|빙어|송어|산천어|동장군|스키/, "winter"],
];

/** 축제 이름에 맞는 첫 프레임. 맞는 말이 없으면 12~2월은 겨울, 나머지는 공연·불꽃. 사용자가 바꿀 수 있다. */
export function themeForFestival(name: string, nowMs: number): FrameThemeId {
  const matched = KEYWORDS.find(([pattern]) => pattern.test(name));
  if (matched) return matched[1];
  const month = Number(new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Seoul", month: "numeric" }).format(new Date(nowMs)));
  return month === 12 || month <= 2 ? "winter" : "firework";
}

/** 프레임 좌표(가로 440 기준). 화면 미리보기와 저장 이미지가 같은 값을 쓴다. */
export const FRAME = {
  width: 440,
  height: 660,
  cells: [
    { x: 22, y: 92, w: 190, h: 228 },
    { x: 228, y: 92, w: 190, h: 228 },
    { x: 22, y: 330, w: 190, h: 228 },
    { x: 228, y: 330, w: 190, h: 228 },
  ],
  pad: 24,
  title: { top: 586, size: 29 },
  date: { top: 627, size: 16 },
  logo: { centerY: 636, height: 18 },
} as const;
