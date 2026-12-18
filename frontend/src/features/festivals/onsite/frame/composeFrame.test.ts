import { describe, expect, it } from "vitest";

import { readableTextColor } from "../shared/canvasExport";
import { coverRect, formatStamp } from "./composeFrame";

describe("포토 프레임", () => {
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
});
