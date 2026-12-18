export const MAX_LENGTH = 12;

export const PHRASES = ["앵콜!", "최고다!", "사랑해요", "여기야!", "입구에서 봐", "생일 축하해"] as const;

export const BOARD_COLORS = [
  { name: "검정 바탕 노랑 글자", ground: "#111114", ink: "#FFD93D" },
  { name: "분홍 바탕 흰 글자", ground: "#C2185B", ink: "#FFFFFF" },
  { name: "하늘 바탕 검정 글자", ground: "#8ED8F8", ink: "#111114" },
] as const;

/** 직접 고르기에서 바탕색·글자색으로 쓰는 색. 여기 없는 색은 기기의 색 고르기 창으로 고른다. */
export const PALETTE = [
  { name: "검정", hex: "#111114" },
  { name: "흰색", hex: "#FFFFFF" },
  { name: "노랑", hex: "#FFD93D" },
  { name: "분홍", hex: "#F74F85" },
  { name: "빨강", hex: "#D92D20" },
  { name: "초록", hex: "#12805C" },
  { name: "파랑", hex: "#1D4ED8" },
] as const;

/** 이보다 낮으면 멀리서 글자를 읽기 어렵다(큰 글자 기준, WCAG). */
export const MIN_CONTRAST = 3;

/** 두 색의 명암비(1~21) */
export function contrastRatio(a: string, b: string): number {
  const luminance = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** 문구 사이 간격(글자 크기의 배수) */
export const GAP_EM = 0.6;

/**
 * 흐르는 문구: 같은 문구를 copies번 이어 붙이고 한 벌 너비만큼 움직이면 끊김 없이 돈다.
 * 짧은 문구일수록 화면을 채우려면 더 많이 이어 붙여야 한다. 걸리는 시간은 글자 수에 비례해
 * 문구 길이와 상관없이 같은 속도로 흐른다.
 */
export function marquee(text: string): { copies: number; durationSec: number } {
  const copies = Math.max(2, Math.ceil(4.5 / (text.length * 0.4 + GAP_EM)) + 1);
  const durationSec = Math.round((text.length * 0.85 + GAP_EM) * 11) / 10;
  return { copies, durationSec };
}
