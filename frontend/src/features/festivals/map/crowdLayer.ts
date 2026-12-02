import type { CrowdMapFeature, CrowdMapResponse, CrowdMapStatus, AvailableMapCrowd, RoadMapFeature } from "./api";

export type CrowdPolygon = { areaCode: string; name: string; level: AvailableMapCrowd["level"]; rings: Array<Array<[number, number]>> };
export type RoadLine = { linkId: string; name: string; level: RoadMapFeature["properties"]["congest_level"]; speedKmh: number; observedAt: string; path: Array<[number, number]> };

const COLORS: Record<AvailableMapCrowd["level"], string> = {
  "여유": "#35b779", "보통": "#f4cf55", "약간 붐빔": "#f39436", "붐빔": "#e45555",
};

export function crowdColor(level: AvailableMapCrowd["level"]): string { return COLORS[level]; }

const ROAD_STYLES = {
  "원활": { color: "#169b77", weight: 2.5, opacity: 0.72 },
  "서행": { color: "#dc9224", weight: 3.5, opacity: 0.9 },
  "정체": { color: "#db5551", weight: 4, opacity: 0.96 },
} as const;
export function roadStyle(level: RoadLine["level"]) { return ROAD_STYLES[level]; }
export function roadColor(level: RoadLine["level"]): string { return roadStyle(level).color; }

export function roadLines(response: CrowdMapResponse | null): RoadLine[] {
  return (response?.layers.road_traffic?.features ?? []).flatMap((feature) => {
    const props = feature.properties;
    if (props.status !== "ok" || !(props.congest_level in ROAD_STYLES)) return [];
    const path = feature.geometry.coordinates.map(([lng, lat]) => [lat, lng] as [number, number]);
    return path.length >= 2 ? [{ linkId: props.link_id, name: props.road_name,
      level: props.congest_level, speedKmh: props.speed_kmh, observedAt: props.observed_at, path }] : [];
  });
}

export function crowdPolygons(response: CrowdMapResponse | null): CrowdPolygon[] {
  if (!response) return [];
  return response.layers.population.features.flatMap((feature: CrowdMapFeature) => {
    const { status, congest_level: level, area_code: areaCode, area_name: name } = feature.properties;
    if (status !== "ok" || !level || !(level in COLORS)) return [];
    const geometry = feature.geometry;
    const polygons = geometry.type === "Polygon"
      ? [geometry.coordinates as number[][][]]
      : geometry.coordinates as number[][][][];
    return polygons.map((rings) => ({ areaCode, name, level,
      rings: rings.map((ring) => ring.map(([lng, lat]) => [lat, lng] as [number, number])),
    })).filter((item) => item.rings.every((ring) => ring.length >= 3));
  });
}

export function crowdStatusText(status: CrowdMapStatus, reason?: string): string {
  if (status === "stale") return "관측 정보가 오래되어 지도에 표시하지 않았어요.";
  if (status === "unsupported") return "서울 외 지역은 인파 지도를 지원하지 않아요.";
  if (reason === "no_approved_mapping") return "확인된 인파 관측 구역이 없어요.";
  if (reason === "crowd_provider_not_real") return "실시간 인파 정보가 연결되지 않았어요.";
  if (status === "unavailable" && !reason) return "서울시 실시간 인파 정보를 가져오지 못했어요. 잠시 후 다시 조회해 주세요.";
  return "표시할 인파 관측 정보가 없어요.";
}
