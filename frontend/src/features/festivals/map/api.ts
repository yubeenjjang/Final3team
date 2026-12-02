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
  | "food"
  | "attraction";

export interface MapFacility {
  facility_id: string;
  category: FacilityCategory;
  name: string;
  lat: number;
  lng: number;
  distance_m: number;
  address?: string | null;
  extra?: Record<string, string | number | boolean | null>;
}

export interface MapCrowd {
  level: "여유" | "보통" | "약간 붐빔" | "붐빔";
  color: "green" | "yellow" | "orange" | "red";
}

export type CrowdMapStatus = "ok" | "stale" | "unavailable" | "unsupported";
export interface CrowdMapFeature {
  type: "Feature";
  geometry: { type: "Polygon" | "MultiPolygon"; coordinates: number[][][] | number[][][][] };
  properties: {
    area_code: string;
    area_name: string;
    status: CrowdMapStatus;
    congest_level: MapCrowd["level"] | null;
    population_min: number | null;
    population_max: number | null;
    observed_at: string | null;
    source: string;
    last_success_used?: boolean;
    latest_fetch_failed?: boolean;
  };
}
export interface CrowdMapResponse {
  festival_id: string;
  coverage: { scope: string; supported: boolean; region_code: string };
  layers: {
    population: { status: CrowdMapStatus; features: CrowdMapFeature[]; reason?: string; last_success_used?: boolean; latest_fetch_failed?: boolean };
    road_traffic?: { status: CrowdMapStatus; features: RoadMapFeature[]; reason?: string; notice?: string; last_success_used?: boolean; latest_fetch_failed?: boolean };
  };
}

export interface RoadMapFeature {
  type: "Feature";
  geometry: { type: "LineString"; coordinates: number[][] };
  properties: {
    link_id: string;
    road_name: string;
    congest_level: "원활" | "서행" | "정체";
    speed_kmh: number;
    observed_at: string;
    time_scope: "road_section";
    status: CrowdMapStatus;
    source: "seoul_citydata";
    last_success_used?: boolean;
    latest_fetch_failed?: boolean;
  };
}

export function getCrowdMap(festivalId: string, layers: { population: boolean; roads: boolean }, signal?: AbortSignal): Promise<CrowdMapResponse> {
  return apiGet<CrowdMapResponse>(`/festivals/${encodeURIComponent(festivalId)}/crowd-map`, {
    signal, query: { include_population: layers.population, include_roads: layers.roads, include_metro_access: false },
  });
}

export interface MetroAreaCrowd {
  area_code: string; area_name: string; distance_m: number; within_radius: boolean;
  status: "ok" | "unavailable"; reason: string | null; level: MapCrowd["level"] | null;
  population_min: number | null; population_max: number | null; observed_at: string | null;
  last_success_used?: boolean; latest_fetch_failed?: boolean;
}
export interface MetroStation {
  station_id: string; name: string; line: string; lat: number; lng: number; distance_m: number;
  crowd: { status: "ok" | "multiple" | "unavailable"; level: MapCrowd["level"] | null; reason: string | null;
    area_code: string | null; area_name: string | null; area_distance_m: number | null;
    matched_areas: Array<{ area_code: string; area_name: string }>;
    areas?: MetroAreaCrowd[];
    population_min: number | null; population_max: number | null; observed_at: string | null; source: string;
    last_success_used?: boolean; latest_fetch_failed?: boolean };
}
export interface MetroStationsResponse { status: string; is_mock: boolean; stations: MetroStation[]; radius_m: number; source?: string; unique_area_lookups?: number }
export function getMetroStations(festivalId: string, signal?: AbortSignal): Promise<MetroStationsResponse> {
  return apiGet<MetroStationsResponse>(`/festivals/${encodeURIComponent(festivalId)}/metro-stations`, { signal });
}

export interface TrafficIncident {
  type: "accident" | "construction" | "event" | "control";
  title: string;
  lat: number;
  lng: number;
  distance_m: number;
  start_at: string | null;
  end_at: string | null;
  source: "police_incident" | "seoul_topis";
}

export interface TrafficIncidentResponse {
  status: "ok" | "stale" | "unavailable" | "unsupported" | "unverified";
  is_mock: boolean;
  observed_at: string | null;
  items: TrafficIncident[];
}

export function getMapTrafficIncidents(festivalId: string, signal?: AbortSignal): Promise<TrafficIncidentResponse> {
  return apiGet<TrafficIncidentResponse>(`/festivals/${encodeURIComponent(festivalId)}/traffic-incidents`, {
    signal,
    query: { radius_m: 2000 },
  });
}

interface FacilitiesResponse {
  items: MapFacility[];
}

export const FACILITY_GROUPS = {
  transport: ["subway_station", "bus_stop", "bike_zone", "taxi_stand"],
  food: ["food", "attraction"],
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
    food: ["축제장 맛집", "한강뷰 카페"], attraction: ["주변 전망 명소", "인근 문화공간"],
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
}): Promise<MapFacility[]> {
  const categories = FACILITY_GROUPS[group];
  if (
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_USE_MOCK_FESTIVALS === "1"
  ) {
    return mockFacilities(lat, lng, categories);
  }
  const response = await apiGet<FacilitiesResponse>(
    `/festivals/${encodeURIComponent(festivalId)}/facilities`,
    {
      query: {
        categories: categories.join(","),
        radius_m: 1500,
        limit_per_category: 10,
      },
      signal,
    },
  );
  return response.items;
}

export async function getMapCrowd(
  festivalId: string,
  signal?: AbortSignal,
): Promise<MapCrowd | null> {
  if (
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_USE_MOCK_FESTIVALS === "1"
  ) {
    return { level: "붐빔", color: "red" };
  }
  const response = await getFestivalCrowd(festivalId, signal);
  const area = response.nearby_areas?.find((item) => item.data)?.data ?? response.areas?.[0];
  return area
    ? { level: area.congest_level, color: area.congest_color }
    : null;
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
  food: "맛집·카페",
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
  food: "🍴",
  attraction: "★",
};
