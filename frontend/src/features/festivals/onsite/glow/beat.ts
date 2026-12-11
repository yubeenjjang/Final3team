/**
 * 박자 번호 → 색. 모든 기기가 서버 시각으로 같은 계산을 하므로 서로 통신하지 않아도 색이 같다.
 * 기준점은 유닉스 시각 0이라 서버가 상태를 저장할 필요가 없다.
 */
export function beatIndex(serverNowMs: number, beatMs: number): number {
  return Math.floor(serverNowMs / beatMs);
}

export function colorAt(serverNowMs: number, beatMs: number, palette: readonly string[]): string {
  const n = palette.length;
  return palette[((beatIndex(serverNowMs, beatMs) % n) + n) % n];
}

/** 움직임 줄이기 설정이면 박자를 2배로 느리게 한다. */
export function effectiveBeatMs(beatMs: number, reducedMotion: boolean): number {
  return reducedMotion ? beatMs * 2 : beatMs;
}

/** 켜기 전 바탕색. */
export const IDLE_COLOR = "#12101F";
