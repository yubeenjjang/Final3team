import type { AvailableMapCrowd } from "./api";

export const MULTI_AREA_COLOR = "#7C3AED";

export function metroMarkerIcon(level: AvailableMapCrowd["level"] | null, multiple = false): string {
  const suffix = multiple ? "multiple" : level === "여유" ? "green" : level === "보통" ? "yellow" : level === "약간 붐빔" ? "orange" : level === "붐빔" ? "red" : "unknown";
  return `/map/metro-station-${suffix}.svg`;
}

export function metroReasonText(reason: string | null): string {
  const messages: Record<string, string> = {
    no_official_area: "역 좌표가 공식 관측 구역 밖에 있어요.",
    uncertain_mapping: "관측 구역 경계 근처라 연결을 확정할 수 없어요.",
    competing_areas: "가까운 공식 관측 구역이 여러 곳이라 연결을 확정할 수 없어요.",
    no_valid_area_data: "주변 관측 구역에서 유효한 최신 인파 정보를 확인하지 못했어요.",
    real_provider_unavailable: "실시간 인파 공급자가 연결되지 않았어요.",
    api_unavailable: "공식 인파 정보를 조회하지 못했어요.",
    invalid_observed_at: "관측 시각을 확인할 수 없어요.",
    stale: "관측 정보가 45분보다 오래됐어요.",
    invalid_level: "공식 혼잡 등급을 확인할 수 없어요.",
    mock_data: "모의 데이터라 실시간 혼잡 등급을 표시하지 않아요.",
  };
  return messages[reason ?? ""] ?? "혼잡 상태를 확인할 수 없어요.";
}
