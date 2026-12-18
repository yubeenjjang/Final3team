import { describe, expect, it } from "vitest";

import { readableTextColor } from "../shared/canvasExport";
import { coverRect, cutsLayout, formatStamp } from "./composeCuts";

describe("축제 네컷 합성", () => {
  it("사진을 비율 유지하며 꽉 채운다", () => {
    const tall = coverRect(1000, 2000, 1000, 1000);
    expect(tall).toEqual({ sx: 0, sy: 500, sw: 1000, sh: 1000 });
    const wide = coverRect(4000, 1000, 1000, 1000);
    expect(wide).toEqual({ sx: 1500, sy: 0, sw: 1000, sh: 1000 });
  });

  it("B-4 시각은 한국 시간으로 찍힌다", () => {
    expect(formatStamp(Date.UTC(2026, 11, 20, 10, 42))).toBe("2026.12.20 19:42");
  });

  it("밝은 색엔 검은 글자, 어두운 색엔 흰 글자", () => {
    expect(readableTextColor("#FFD166")).toBe("#12101F");
    expect(readableTextColor("#7B2CBF")).toBe("#FFFFFF");
  });

  it("세로 띠는 4줄, 네모는 2×2이고 사진끼리 겹치거나 종이 밖으로 나가지 않는다", () => {
    const strip = cutsLayout("strip");
    expect(new Set(strip.cells.map((c) => c.x)).size).toBe(1);
    expect(new Set(strip.cells.map((c) => c.y)).size).toBe(4);
    const square = cutsLayout("square");
    expect(new Set(square.cells.map((c) => c.x)).size).toBe(2);
    expect(new Set(square.cells.map((c) => c.y)).size).toBe(2);
    for (const { width, height, cells } of [strip, square]) {
      cells.forEach((a, i) => {
        expect(a.x + a.w).toBeLessThan(width);
        expect(a.y + a.h).toBeLessThan(height);
        cells.slice(i + 1).forEach((b) => expect(a.x + a.w <= b.x || a.y + a.h <= b.y || b.x + b.w <= a.x).toBe(true));
      });
    }
  });
});
