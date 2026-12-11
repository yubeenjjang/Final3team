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
