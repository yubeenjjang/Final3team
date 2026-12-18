import { describe, expect, it } from "vitest";
import { parseMeetingMapPlace } from "./selection";

describe("meeting place map selection", () => {
  it("preserves the selected place and coordinates", () => {
    expect(parseMeetingMapPlace({ meeting_name: "신촌역", meeting_address: "서울 마포구", meeting_lat: "37.555", meeting_lng: "126.937" }))
      .toEqual({ name: "신촌역", address: "서울 마포구", lat: 37.555, lng: 126.937 });
  });
  it("ignores missing, repeated or invalid coordinates", () => {
    for (const value of ["", "NaN", "Infinity", "91", ["37.5"]]) {
      expect(parseMeetingMapPlace({ meeting_name: "역", meeting_lat: value, meeting_lng: "127" })).toBeNull();
    }
  });
});
