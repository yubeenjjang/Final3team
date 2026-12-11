import { describe, expect, it, vi } from "vitest";

import { readableTextColor } from "../shared/canvasExport";
import { coverRect, formatStamp } from "../frame/composeFrame";
import { beatIndex, colorAt, effectiveBeatMs } from "./beat";
import { syncClock } from "./clockSync";

const PALETTE = ["#FFB547", "#FF6F91", "#7AA7FF", "#5EE0B5"];

describe("박자 → 색", () => {
  it("같은 서버 시각이면 어느 기기든 같은 색", () => {
    const t = 1_765_000_000_123;
    expect(colorAt(t, 1200, PALETTE)).toBe(colorAt(t, 1200, [...PALETTE]));
  });

  it("박자가 바뀔 때만 색이 바뀐다", () => {
    expect(beatIndex(1199, 1200)).toBe(0);
    expect(beatIndex(1200, 1200)).toBe(1);
    expect(colorAt(0, 1200, PALETTE)).toBe(PALETTE[0]);
    expect(colorAt(1200 * 5, 1200, PALETTE)).toBe(PALETTE[1]);
  });

  it("B-3 움직임 줄이기 설정이면 2배 느리다", () => {
    expect(effectiveBeatMs(1200, true)).toBe(2400);
    expect(effectiveBeatMs(1200, false)).toBe(1200);
  });
});

describe("서버 시각 맞추기", () => {
  it("B-2 기기 시계와 상관없이 서버 시각을 추정한다", async () => {
    // 기기의 performance 시계는 0부터, 서버는 아주 큰 값. 왕복 20ms 가운데로 맞춘다.
    let local = 0;
    const now = () => local;
    const server = 1_765_000_000_000;
    const clock = await syncClock(async () => {
      local += 10;
      const value = server + local;
      local += 10;
      return value;
    }, 3, now);
    expect(Math.abs(clock() - (server + local))).toBeLessThanOrEqual(1);
  });

  it("왕복 시간이 가장 짧은 표본을 쓴다", async () => {
    let local = 0;
    const delays = [200, 10, 300];
    let i = 0;
    const clock = await syncClock(async () => {
      const d = delays[i++];
      local += d / 2;
      const value = 5_000 + local;
      local += d / 2;
      return value;
    }, 3, () => local);
    expect(Math.abs(clock() - (5_000 + local))).toBeLessThanOrEqual(1);
  });
});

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

describe("저장과 공유는 따로", () => {
  it("저장은 공유를 지원하는 기기에서도 공유 창을 열지 않고 내려받는다", async () => {
    const { downloadBlob } = await import("../shared/canvasExport");
    const share = vi.fn();
    Object.defineProperty(navigator, "share", { value: share, configurable: true });
    Object.defineProperty(navigator, "canShare", { value: () => true, configurable: true });
    URL.createObjectURL = vi.fn(() => "blob:test");
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    downloadBlob(new Blob(["x"], { type: "image/jpeg" }), "frame.jpg");
    expect(click).toHaveBeenCalledTimes(1);
    expect(share).not.toHaveBeenCalled();
    click.mockRestore();
  });
});
