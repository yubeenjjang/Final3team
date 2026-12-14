import { apiGet } from "@/lib/api/client";

/** A90 응원봉 모드 응답. */
export interface GlowConfig {
  festival_id: string;
  onsite_available: boolean;
  server_now_ms: number;
  beat_ms: number;
  palette: string[];
  is_mock?: boolean;
}

export function getGlowConfig(festivalId: string, signal?: AbortSignal): Promise<GlowConfig> {
  return apiGet<GlowConfig>(`/festivals/${encodeURIComponent(festivalId)}/glow`, { signal, timeoutMs: 5000 });
}
