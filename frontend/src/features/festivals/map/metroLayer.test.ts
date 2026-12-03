import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { crowdColor } from "./crowdLayer";
import { MULTI_AREA_COLOR, metroMarkerIcon } from "./metroLayer";
import type { AvailableMapCrowd } from "./api";

describe("metro marker colours", () => {
  it.each(["여유", "보통", "약간 붐빔", "붐빔"] as AvailableMapCrowd["level"][])("uses the official polygon colour for %s", (level) => {
    const icon = metroMarkerIcon(level);
    const svg = readFileSync(join(process.cwd(), "public", icon), "utf8").toLowerCase();
    expect(svg).toContain(crowdColor(level).toLowerCase());
  });

  it("uses grey for unknown status", () => {
    const icon = metroMarkerIcon(null);
    expect(readFileSync(join(process.cwd(), "public", icon), "utf8").toLowerCase()).toContain("#9ca3af");
  });

  it("uses a distinct metro icon for multiple official areas", () => {
    const icon = metroMarkerIcon(null, true);
    expect(icon).not.toBe(metroMarkerIcon(null));
    expect(readFileSync(join(process.cwd(), "public", icon), "utf8").toLowerCase())
      .toContain(MULTI_AREA_COLOR.toLowerCase());
  });
});
