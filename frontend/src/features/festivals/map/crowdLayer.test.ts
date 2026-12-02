import { describe, expect, it } from "vitest";
import { crowdPolygons, crowdStatusText, roadLines } from "./crowdLayer";
import type { CrowdMapResponse } from "./api";

const base: CrowdMapResponse = {
  festival_id: "fst_test", coverage: { scope: "seoul_only", region_code: "SEOUL", supported: true },
  layers: { population: { status: "ok", features: [
    { type: "Feature", geometry: { type: "Polygon", coordinates: [[[126.97, 37.57], [126.98, 37.57], [126.97, 37.58]]] },
      properties: { area_code: "POI009", area_name: "광화문·덕수궁", status: "ok", congest_level: "보통", population_min: 100, population_max: 200, observed_at: "2026-11-30T12:00:00+09:00", source: "seoul_citydata" } },
  ] } },
};

describe("population crowd layer", () => {
  it("converts GeoJSON longitude-latitude coordinates into map latitude-longitude coordinates", () => {
    expect(crowdPolygons(base)[0].rings[0][0]).toEqual([37.57, 126.97]);
  });

  it("does not draw stale or unavailable observations as current crowd", () => {
    const stale: CrowdMapResponse = { ...base, layers: { population: { status: "stale", features: [
      { ...base.layers.population.features[0], properties: { ...base.layers.population.features[0].properties, status: "stale" } },
    ] } } };
    expect(crowdPolygons(stale)).toEqual([]);
    expect(crowdStatusText("stale")).toContain("오래");
    expect(crowdStatusText("unsupported")).toContain("서울 외");
    expect(crowdStatusText("unavailable", "no_approved_mapping")).toContain("관측 구역");
    expect(crowdStatusText("unavailable")).toContain("가져오지 못했어요");
  });

  it("keeps vehicle lines separate and does not draw stale road data", () => {
    const road = { type: "Feature" as const, geometry: { type: "LineString" as const, coordinates: [[126.97, 37.57], [126.98, 37.57]] },
      properties: { link_id: "101", road_name: "종로", congest_level: "서행" as const,
        speed_kmh: 20, observed_at: "2026-12-01T10:00:00+09:00", time_scope: "road_section" as const,
        status: "ok" as const, source: "seoul_citydata" as const } };
    const response: CrowdMapResponse = { ...base, layers: { ...base.layers, road_traffic: { status: "ok", features: [road] } } };
    expect(roadLines(response)[0].path[0]).toEqual([37.57, 126.97]);
    const stale: CrowdMapResponse = { ...response, layers: { ...response.layers,
      road_traffic: { status: "stale", features: [{ ...road, properties: { ...road.properties, status: "stale" } }] },
    } };
    expect(roadLines(stale)).toEqual([]);
  });
});
