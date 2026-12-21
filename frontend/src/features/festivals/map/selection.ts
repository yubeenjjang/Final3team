import { FACILITY_GROUPS, type FacilityCategory, type FacilityGroup } from "./api";

function isFacilityGroup(value: string | undefined): value is FacilityGroup {
  return value !== undefined && Object.prototype.hasOwnProperty.call(FACILITY_GROUPS, value);
}

// 축제 상세 '주변 정보'에서 넘어온 /map?festival=&group=&category= 값. 잘못된 값은 무시한다.
export function parseMapSelection(params: {
  festival?: string;
  group?: string;
  category?: string;
}): {
  festivalId: string | null;
  group: FacilityGroup;
  category: FacilityCategory | "all";
} {
  const group = isFacilityGroup(params.group) ? params.group : "transport";
  const categories: readonly string[] = FACILITY_GROUPS[group];
  const category =
    isFacilityGroup(params.group) && params.category && categories.includes(params.category)
      ? (params.category as FacilityCategory)
      : "all";
  const festivalId = params.festival?.trim() ? params.festival.trim().slice(0, 64) : null;
  return { festivalId, group, category };
}

export interface MeetingMapPlace {
  name: string;
  address: string;
  lat: number;
  lng: number;
}

export function parseMeetingMapPlace(params: Record<string, unknown>): MeetingMapPlace | null {
  const { meeting_name: name, meeting_address: address, meeting_lat: latText, meeting_lng: lngText } = params;
  if (typeof name !== "string" || !name.trim() || typeof latText !== "string" || !latText.trim()
    || typeof lngText !== "string" || !lngText.trim()) return null;
  const lat = Number(latText);
  const lng = Number(lngText);
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) return null;
  return { name: name.trim().slice(0, 200), address: typeof address === "string" ? address.slice(0, 500) : "", lat, lng };
}
