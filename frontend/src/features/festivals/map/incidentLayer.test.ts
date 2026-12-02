import { describe, expect, it } from "vitest";
import { activeTrafficIncidents } from "./incidentLayer";
import type { TrafficIncidentResponse } from "./api";

const now = Date.parse("2026-12-01T12:00:00+09:00");
const incident = {
  type: "accident" as const,
  title: "교통사고",
  lat: 37.57,
  lng: 126.98,
  distance_m: 300,
  start_at: "2026-12-01T11:00:00+09:00",
  end_at: "2026-12-01T13:00:00+09:00",
  source: "seoul_topis" as const,
};
const response: TrafficIncidentResponse = {
  status: "ok", is_mock: false, observed_at: "2026-12-01T12:00:00+09:00", items: [incident],
};

describe("activeTrafficIncidents", () => {
  it("shows only real incidents active at the current time", () => {
    expect(activeTrafficIncidents(response, now)).toEqual([incident]);
    expect(activeTrafficIncidents({ ...response, is_mock: true }, now)).toEqual([]);
    expect(activeTrafficIncidents({ ...response, status: "stale" }, now)).toEqual([]);
  });

  it("excludes future, expired, untimed, and invalid locations", () => {
    expect(activeTrafficIncidents({ ...response, items: [
      { ...incident, start_at: "2026-12-01T13:00:00+09:00" },
      { ...incident, end_at: "2026-12-01T11:00:00+09:00" },
      { ...incident, start_at: null },
      { ...incident, lat: 999 },
    ] }, now)).toEqual([]);
  });
});
