import type { TrafficIncident, TrafficIncidentResponse } from "./api";

export const INCIDENT_LABELS: Record<TrafficIncident["type"], string> = {
  accident: "사고",
  construction: "공사",
  event: "행사",
  control: "통제",
};

export const INCIDENT_SOURCES: Record<TrafficIncident["source"], string> = {
  police_incident: "경찰청 교통돌발",
  seoul_topis: "서울 TOPIS",
};

export function activeTrafficIncidents(response: TrafficIncidentResponse | null, now = Date.now()): TrafficIncident[] {
  if (!response || response.is_mock || response.status !== "ok") return [];
  return response.items.filter((item) => {
    const start = item.start_at ? Date.parse(item.start_at) : NaN;
    const end = item.end_at ? Date.parse(item.end_at) : Infinity;
    return Number.isFinite(item.lat) && Number.isFinite(item.lng)
      && Math.abs(item.lat) <= 90 && Math.abs(item.lng) <= 180
      && Number.isFinite(start) && start <= now && end >= now;
  });
}
