import { apiGet } from "@/lib/api/client";

export interface OnsiteFestival {
  festival_id: string;
  name: string;
  /** 왜 떴는지: 빙고 진행 중 · 오늘 동행 약속 · 찜 */
  reasons: Array<"bingo" | "companion" | "favorite">;
  bingo_done?: number | null;
  meet_at?: string | null;
}

/** A92 진행 중인 내 축제(최대 5곳). 앱 머리의 "● 현장" 알약이 쓴다. */
export function getMyOnsiteFestivals(signal?: AbortSignal): Promise<{ items: OnsiteFestival[] }> {
  return apiGet<{ items: OnsiteFestival[] }>("/me/onsite-festivals", { signal });
}

export interface OnsiteStatus {
  /** 진행 중인 축제(또는 운영이 아닐 때 시연용으로 지정한 축제)인지 */
  onsite_available: boolean;
  server_now_ms: number;
}

/** A90 현장 기능을 열 수 있는지와 서버 시각. 박자·색(beat_ms·palette)은 이제 화면에서 쓰지 않는다. */
export function getOnsiteStatus(festivalId: string, signal?: AbortSignal): Promise<OnsiteStatus> {
  return apiGet<OnsiteStatus>(`/festivals/${encodeURIComponent(festivalId)}/glow`, { signal, timeoutMs: 5000 });
}
