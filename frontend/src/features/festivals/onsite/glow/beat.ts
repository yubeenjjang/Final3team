/**
 * 응원봉 박자 계산. 모든 기기가 서버 시각으로 같은 계산을 하므로 서로 통신하지 않아도 맞는다.
 * 기준점은 유닉스 시각 0이라 서버가 상태를 저장할 필요가 없다.
 *
 * - 밝기: beat_ms 한 번에 한 번 숨쉬듯 밝아졌다 어두워진다(CSS 애니메이션, 시작 위치만 서버 시각으로 맞춤).
 * - 색: 박자 COLOR_HOLD_BEATS번(약 3분, 노래 한 곡)마다 한 번만 바뀐다.
 * - 객석 물결: 자리마다 WAVE_STEP_MS씩 늦게 밝아져 객석에 파도가 생긴다.
 */
export function beatIndex(serverNowMs: number, beatMs: number): number {
  return Math.floor(serverNowMs / beatMs);
}

export function colorAt(serverNowMs: number, beatMs: number, palette: readonly string[]): string {
  const n = palette.length;
  return palette[((beatIndex(serverNowMs, beatMs) % n) + n) % n];
}

/** 색이 한 번 바뀌는 데 걸리는 박자 수. 3초 박자면 3분. */
export const COLOR_HOLD_BEATS = 60;

export function colorPeriodMs(beatMs: number): number {
  return beatMs * COLOR_HOLD_BEATS;
}

/** 객석 물결: 왼쪽(0)·가운데(1)·오른쪽(2). null이면 물결을 쓰지 않는다. */
export type Seat = 0 | 1 | 2;
export const SEATS: readonly { seat: Seat; label: string }[] = [
  { seat: 0, label: "왼쪽" },
  { seat: 1, label: "가운데" },
  { seat: 2, label: "오른쪽" },
];
export const WAVE_STEP_MS = 600;

export function waveOffsetMs(seat: Seat | null): number {
  return seat === null ? 0 : seat * WAVE_STEP_MS;
}

/** 물결 그림의 막대 i(0~8): 세 개씩 한 자리, 가운데 막대가 그 자리의 휴대폰과 같은 순간에 밝아진다. */
export function crowdBarOffsetMs(i: number): number {
  return Math.floor(i / 3) * WAVE_STEP_MS + ((i % 3) - 1) * (WAVE_STEP_MS / 4);
}

/**
 * 숨쉬기 애니메이션을 지금 붙일 때 줄 animation-delay(ms, 0 이하).
 * 음수 delay는 "이미 그만큼 진행된 상태로 시작"이라, 늦게 켠 기기도 먼저 켠 기기와 같은 밝기에서 시작한다.
 */
export function breathDelayMs(serverNowMs: number, beatMs: number, offsetMs = 0): number {
  const phase = (((serverNowMs - offsetMs) % beatMs) + beatMs) % beatMs;
  return phase === 0 ? 0 : -phase;
}

/** 켜기 전 바탕색. */
export const IDLE_COLOR = "#12101F";
