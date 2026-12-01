import { describe, expect, it } from "vitest";
import { selectFoodFacilitiesByDistance, type MapFacility } from "./api";

function facility(distance: number, index: number): MapFacility {
  return {
    facility_id: `store_${index}`,
    category: "convenience_store",
    name: `편의점 ${index}`,
    lat: 37.57,
    lng: 126.97,
    distance_m: distance,
  };
}

describe("selectFoodFacilitiesByDistance", () => {
  it("selects 6, 6, and 8 places from the three distance bands", () => {
    const distances = [
      ...Array.from({ length: 9 }, (_, index) => 40 + index * 20),
      ...Array.from({ length: 9 }, (_, index) => 320 + index * 35),
      ...Array.from({ length: 11 }, (_, index) => 720 + index * 60),
      1600,
    ];
    const selected = selectFoodFacilitiesByDistance(
      distances.map((distance, index) => facility(distance, index)).reverse(),
    );

    expect(selected).toHaveLength(20);
    expect(selected.filter((item) => item.distance_m <= 300)).toHaveLength(6);
    expect(selected.filter((item) => item.distance_m > 300 && item.distance_m <= 700)).toHaveLength(6);
    expect(selected.filter((item) => item.distance_m > 700 && item.distance_m <= 1500)).toHaveLength(8);
    expect(selected.some((item) => item.distance_m > 1500)).toBe(false);
  });

  it("fills empty distance bands with remaining nearby places", () => {
    const selected = selectFoodFacilitiesByDistance(
      Array.from({ length: 12 }, (_, index) => facility(40 + index * 15, index)),
    );

    expect(selected).toHaveLength(12);
    expect(new Set(selected.map((item) => item.facility_id)).size).toBe(12);
  });
});
