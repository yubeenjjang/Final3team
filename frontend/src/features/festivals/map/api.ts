import type { MapViewport } from "@/components/KakaoMap";
import { apiGet } from "@/lib/api/client";
import { getFestivalCrowd } from "@/features/festivals/live-info/api";

export type FacilityCategory =
  | "toilet"
  | "parking"
  | "hospital"
  | "emergency"
  | "subway_station"
  | "bus_stop"
  | "bike_zone"
  | "taxi_stand"
  | "accommodation"
  | "attraction";

export interface MapFacility {
  facility_id: string;
  category: FacilityCategory;
  name: string;
  lat: number;
  lng: number;
  distance_m: number;
  address?: string | null;
  source?: string | null;
  ref_code?: string | null;
  extra?: Record<string, string | number | boolean | null>;
}

export interface MapCrowdZone {
  level: "여유" | "보통" | "약간 붐빔" | "붐빔";
  color: "green" | "yellow" | "orange" | "red";
  areaName: string;
  message?: string | null;
  populationMin?: number | null;
  populationMax?: number | null;
  observedAt?: string | null;
  isEstimate?: boolean | null;
  stale?: boolean;
  center?: { lat: number; lng: number } | null;
  boundary: Array<Array<{ lat: number; lng: number }>>;
}

export interface AvailableMapCrowd extends MapCrowdZone {
  available: true;
  zones: MapCrowdZone[];
}

export interface UnavailableMapCrowd {
  available: false;
  reason: string;
  message?: string | null;
}

export type MapCrowd = AvailableMapCrowd | UnavailableMapCrowd;

// Legacy crowd-map layers retained alongside the newer festival exploration UI.
export type CrowdMapStatus = "ok" | "stale" | "unavailable" | "unsupported";
export interface CrowdMapFeature {
  type: "Feature";
  geometry: { type: "Polygon" | "MultiPolygon"; coordinates: number[][][] | number[][][][] };
  properties: {
    area_code: string; area_name: string; status: CrowdMapStatus;
    congest_level: AvailableMapCrowd["level"] | null;
    population_min: number | null; population_max: number | null;
    observed_at: string | null; source: string;
    last_success_used?: boolean; latest_fetch_failed?: boolean;
  };
}
export interface RoadMapFeature {
  type: "Feature"; geometry: { type: "LineString"; coordinates: number[][] };
  properties: { link_id: string; road_name: string; congest_level: "원활" | "서행" | "정체";
    speed_kmh: number; observed_at: string; time_scope: "road_section";
    status: CrowdMapStatus; source: "seoul_citydata";
    last_success_used?: boolean; latest_fetch_failed?: boolean };
}
export interface CrowdMapResponse {
  festival_id: string;
  coverage: { scope: string; supported: boolean; region_code: string };
  layers: {
    population: { status: CrowdMapStatus; features: CrowdMapFeature[]; reason?: string };
    road_traffic?: { status: CrowdMapStatus; features: RoadMapFeature[]; reason?: string; notice?: string };
  };
}
export function getCrowdMap(festivalId: string, layers: { population: boolean; roads: boolean }, signal?: AbortSignal, viewport?: MapViewport): Promise<CrowdMapResponse> {
  return apiGet<CrowdMapResponse>(`/festivals/${encodeURIComponent(festivalId)}/crowd-map`, {
    signal, query: { include_population: layers.population, include_roads: layers.roads, include_metro_access: false, ...viewport },
  });
}
export interface TrafficIncident { type: "accident" | "construction" | "event" | "control"; title: string;
  lat: number; lng: number; distance_m: number; start_at: string | null; end_at: string | null;
  source: "police_incident" | "seoul_topis" }
export interface TrafficIncidentResponse { status: "ok" | "stale" | "unavailable" | "unsupported" | "unverified";
  is_mock: boolean; observed_at: string | null; items: TrafficIncident[] }
export function getMapTrafficIncidents(festivalId: string, signal?: AbortSignal): Promise<TrafficIncidentResponse> {
  return apiGet<TrafficIncidentResponse>(`/festivals/${encodeURIComponent(festivalId)}/traffic-incidents`, { signal, query: { radius_m: 2000 } });
}
export interface MetroStation { station_id: string; name: string; line: string; lat: number; lng: number; distance_m: number;
  crowd: { status: "ok" | "multiple" | "unavailable"; level: AvailableMapCrowd["level"] | null;
    reason: string | null; source: string } }
export interface MetroStationsResponse { status: string; is_mock: boolean; stations: MetroStation[]; radius_m: number; source?: string }
export function getMetroStations(festivalId: string, signal?: AbortSignal): Promise<MetroStationsResponse> {
  return apiGet<MetroStationsResponse>(`/festivals/${encodeURIComponent(festivalId)}/metro-stations`, { signal });
}

type FacilityStatus = "ok" | "stale" | "unavailable" | "unverified" | "unsupported";

export interface MapFacilitiesResult {
  items: MapFacility[];
  status?: FacilityStatus;
  categories_status?: Partial<Record<FacilityCategory, FacilityStatus>>;
  error?: { code: string; message: string } | null;
}

export function getFacilityStatus(
  result: MapFacilitiesResult | null,
  category: FacilityCategory,
): FacilityStatus | undefined {
  return result?.categories_status?.[category] ?? result?.status;
}

const BUS_STOP_MERGE_DISTANCE_M = 35;
const COLOCATED_FACILITY_DISTANCE_M = 8;
const FOOD_DISTANCE_BANDS = [
  { minExclusive: -1, maxInclusive: 300, limit: 6 },
  { minExclusive: 300, maxInclusive: 700, limit: 6 },
  { minExclusive: 700, maxInclusive: 1500, limit: 8 },
] as const;

function normalizeBusStopName(name: string): string {
  return name
    .normalize("NFKC")
    .toLocaleLowerCase("ko-KR")
    .replace(/(?:버스)?정류장|정류소/g, "")
    .replace(/[\s\-_.·,()[\]{}]/g, "");
}

function distanceBetweenFacilities(left: MapFacility, right: MapFacility): number {
  const latitudeRadians = ((left.lat + right.lat) / 2) * (Math.PI / 180);
  const latitudeMeters = (left.lat - right.lat) * 111_320;
  const longitudeMeters = (left.lng - right.lng) * 111_320 * Math.cos(latitudeRadians);
  return Math.hypot(latitudeMeters, longitudeMeters);
}

/**
 * 서울 버스 데이터에는 같은 정류장을 방향/승강장별 행으로 나눈 항목이 섞여 있다.
 * 지도에서는 이들을 모두 표시하면 한 장소에 마커가 2~3개 겹쳐 보이므로,
 * ARS 번호가 같거나 이름이 같고 가까운 정류장은 가장 가까운 한 항목으로 묶는다.
 * 대표 항목의 원본 좌표는 그대로 사용하며 화면상 보정을 위해 좌표를 이동시키지 않는다.
 */
export function deduplicateMapFacilities(items: MapFacility[]): MapFacility[] {
  const result: MapFacility[] = [];

  // API가 가까운 순서로 내려 주므로 먼저 나온(가장 가까운) 대표 항목을 유지한다.
  // 다른 시설 종류의 기존 순서는 바꾸지 않는다.
  for (const item of items) {
    if (item.category !== "bus_stop") {
      result.push(item);
      continue;
    }

    const normalizedName = normalizeBusStopName(item.name);
    const duplicate = result.some((candidate) => {
      if (candidate.category !== "bus_stop") return false;
      if (item.ref_code && candidate.ref_code && item.ref_code === candidate.ref_code) return true;

      const distance = distanceBetweenFacilities(item, candidate);
      if (distance <= COLOCATED_FACILITY_DISTANCE_M) return true;
      return Boolean(normalizedName) &&
        normalizedName === normalizeBusStopName(candidate.name) &&
        distance <= BUS_STOP_MERGE_DISTANCE_M;
    });

    if (!duplicate) result.push(item);
  }

  return result;
}

/**
 * 가까운 장소만 결과를 차지하지 않도록 숙소·관광 후보를 거리대별로 고르게 고른다.
 * 각 구간 안에서는 가까운 순서를 유지하며 최대 20곳만 지도에 노출한다.
 */
export function selectFoodFacilitiesByDistance(items: MapFacility[]): MapFacility[] {
  const selected = FOOD_DISTANCE_BANDS.flatMap(({ minExclusive, maxInclusive, limit }) =>
    items
      .filter((item) => item.distance_m > minExclusive && item.distance_m <= maxInclusive)
      .sort((left, right) => left.distance_m - right.distance_m)
      .slice(0, limit),
  );
  // 특정 거리대에 후보가 부족하더라도 화면 전체가 4~5곳으로 줄지 않도록,
  // 아직 선택되지 않은 1.5km 이내 후보를 가까운 순으로 보충한다.
  const selectedIds = new Set(selected.map((item) => item.facility_id));
  const supplements = items
    .filter((item) => item.distance_m <= 1500 && !selectedIds.has(item.facility_id))
    .sort((left, right) => left.distance_m - right.distance_m)
    .slice(0, Math.max(0, 20 - selected.length));
  return [...selected, ...supplements];
}

export const FACILITY_GROUPS = {
  transport: ["subway_station", "bus_stop", "bike_zone"],
  food: ["accommodation", "attraction"],
  safety: ["toilet", "parking", "hospital", "emergency"],
} as const satisfies Record<string, readonly FacilityCategory[]>;

export type FacilityGroup = keyof typeof FACILITY_GROUPS;

function mockFacilities(
  lat: number,
  lng: number,
  categories: readonly FacilityCategory[],
): MapFacility[] {
  const names: Record<FacilityCategory, readonly string[]> = {
    toilet: ["축제장 공중화장실", "한강공원 공중화장실"], parking: ["축제장 공영주차장", "인근 노상주차장"],
    hospital: ["지역 종합병원", "가까운 내과의원"], emergency: ["지역 응급의료센터", "24시간 응급실"],
    subway_station: ["주변 지하철역", "인근 환승역"], bus_stop: ["축제장 버스정류장", "인근 버스정류장"],
    bike_zone: ["공공자전거 대여소", "자전거 주차장"], taxi_stand: ["택시 승강장", "인근 택시 승강장"],
    accommodation: ["축제장 인근 호텔", "가까운 숙소"],
    attraction: ["주변 전망 명소", "인근 문화공간"],
  };
  return categories.flatMap((category, categoryIndex) => names[category].map((name, itemIndex) => {
    const index = categoryIndex * 2 + itemIndex;
    const angle = (index / (categories.length * 2)) * Math.PI * 2 - Math.PI / 2;
    const radius = 0.004 + (index % 3) * 0.002;
    return { facility_id: `mock_${category}_${itemIndex}`, category, name,
      lat: lat + Math.sin(angle) * radius, lng: lng + Math.cos(angle) * radius,
      distance_m: 220 + index * 130 };
  }));
}

export async function listMapFacilities({
  festivalId,
  lat,
  lng,
  group,
  signal,
}: {
  festivalId: string;
  lat: number;
  lng: number;
  group: FacilityGroup;
  signal?: AbortSignal;
}): Promise<MapFacilitiesResult> {
  const categories = FACILITY_GROUPS[group];
  if (
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_USE_MOCK_FESTIVALS === "1"
  ) {
    const mocked = mockFacilities(lat, lng, categories);
    return { items: group === "food" ? selectFoodFacilitiesByDistance(mocked) : mocked };
  }
  const response = await apiGet<MapFacilitiesResult>(
    `/festivals/${encodeURIComponent(festivalId)}/facilities`,
    {
      query: {
        categories: categories.join(","),
        radius_m: 1500,
        // 숙소·관광은 거리대별 후보를 고르기 위해 분류별 후보를 조금 더 받는다.
        limit_per_category: group === "food" ? 20 : 10,
      },
      signal,
      timeoutMs: 12_000,
    },
  );
  const deduplicated = deduplicateMapFacilities(response.items);
  return {
    ...response,
    items: group === "food" ? selectFoodFacilitiesByDistance(deduplicated) : deduplicated,
  };
}

export async function getMapCrowd(
  festivalId: string,
  signal?: AbortSignal,
): Promise<MapCrowd | null> {
  if (
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_USE_MOCK_FESTIVALS === "1"
  ) {
    const zones: MapCrowdZone[] = [
      {
        level: "붐빔",
        color: "red",
        areaName: "축제장 중심",
        message: "축제장 중심이 붐비고 있어요.",
        populationMin: 4200,
        populationMax: 5600,
        observedAt: new Date().toISOString(),
        isEstimate: true,
        center: null,
        boundary: [],
      },
      {
        level: "보통",
        color: "yellow",
        areaName: "축제장 북쪽",
        center: null,
        boundary: [],
      },
      {
        level: "여유",
        color: "green",
        areaName: "축제장 동쪽",
        center: null,
        boundary: [],
      },
    ];
    return {
      available: true,
      ...zones[0]!,
      zones,
    };
  }
  const response = await getFestivalCrowd(festivalId, signal);
  const zones: MapCrowdZone[] = [];
  const nearbyAreas = [...(response.nearby_areas ?? [])].sort(
    (left, right) => left.distance_m - right.distance_m,
  );
  for (const nearby of nearbyAreas) {
    const area = nearby.data;
    if (!area) continue;
    zones.push({
      level: area.congest_level,
      color: area.congest_color,
      areaName: nearby.area_name ?? area.area_name,
      message: area.congest_message,
      populationMin: area.population_min,
      populationMax: area.population_max,
      observedAt: area.observed_at,
      isEstimate: nearby.is_estimate ?? response.is_estimate,
      stale: nearby.status === "stale" || response.status === "stale",
      center: area.center ?? nearby.center ?? null,
      boundary: area.boundary ?? nearby.boundary ?? [],
    });
  }
  if (zones.length === 0) {
    for (const area of response.areas ?? []) {
      zones.push({
        level: area.congest_level,
        color: area.congest_color,
        areaName: area.area_name,
        message: area.congest_message,
        populationMin: area.population_min,
        populationMax: area.population_max,
        observedAt: area.observed_at,
        isEstimate: response.is_estimate,
        stale: response.status === "stale",
        center: area.center ?? null,
        boundary: area.boundary ?? [],
      });
    }
  }
  const primary = zones[0];
  return primary
    ? {
        available: true,
        ...primary,
        zones,
      }
    : {
        available: false,
        reason: response.unsupported_reason === "outside_seoul"
          ? "서울 외 미지원"
          : response.unsupported_reason === "missing_coordinates"
            ? "위치 확인 필요"
            : response.unsupported_reason === "no_approved_mapping"
              ? "혼잡 연결 대기"
              : response.unsupported_reason === "no_nearby_areas"
                ? "주변 구역 없음"
                : "정보 없음",
        message: response.error?.message ?? response.notices?.[0] ?? null,
      };
}

export const FACILITY_LABELS: Record<FacilityCategory, string> = {
  toilet: "화장실",
  parking: "주차장",
  hospital: "병원",
  emergency: "응급실",
  subway_station: "지하철역",
  bus_stop: "버스정류장",
  bike_zone: "자전거주차장",
  taxi_stand: "택시승강장",
  accommodation: "숙소",
  attraction: "관광지",
};

export const FACILITY_SYMBOLS: Record<FacilityCategory, string> = {
  toilet: "🚻",
  parking: "P",
  hospital: "H",
  emergency: "+",
  subway_station: "🚇",
  bus_stop: "🚌",
  bike_zone: "🚲",
  taxi_stand: "🚕",
  accommodation: "🏨",
  attraction: "★",
};
