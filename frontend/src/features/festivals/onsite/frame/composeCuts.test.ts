import { describe, expect, it, vi } from "vitest";

import { readableTextColor } from "../shared/canvasExport";
import { composeCuts, coverRect, formatStamp } from "./composeCuts";
import { FRAME_THEMES, themeForFestival } from "./frameThemes";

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

  it("뒤 그림, 사진 네 장, 앞 그림 순서로 겹치고 축제 이름과 날짜를 넣는다", () => {
    const ctx = { scale: vi.fn(), drawImage: vi.fn(), fillText: vi.fn(), measureText: () => ({ width: 10 }), save: vi.fn(), restore: vi.fn() };
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(ctx as never);
    const photo = (id: string) => ({ id, width: 100, height: 100 }) as unknown as HTMLCanvasElement;
    const [back, front] = [photo("back"), photo("front")];
    const photos = ["a", "b", "c", "d"].map(photo);
    const canvas = composeCuts(photos, { theme: FRAME_THEMES[0], title: "광화문 마켓", date: "2026.12.29" }, "sans", { back, front, logo: null });
    expect(ctx.drawImage.mock.calls.map(([image]) => image)).toEqual([back, ...photos, front]);
    expect(ctx.fillText.mock.calls.map(([text]) => text)).toEqual(["광화문 마켓", "2026.12.29", "놀다가"]);
    expect([canvas.width, canvas.height]).toEqual([1320, 1980]);
    vi.restoreAllMocks();
  });
});

describe("축제 이름으로 첫 프레임 고르기", () => {
  const winter = Date.UTC(2026, 11, 29);
  const summer = Date.UTC(2026, 6, 1);
  it.each([
    ["서울빛초롱축제", "lantern"], ["해운대 빛축제", "lantern"], ["제천빨간오뎅축제", "food"],
    ["운정호수공원 불꽃축제", "firework"], ["광안리 M(Marvelous) 드론 × 레이저쇼", "firework"],
    ["럭키칠곡 크리스마스 마켓", "winter"], ["양평빙송어축제", "winter"],
  ])("%s → %s", (name, id) => expect(themeForFestival(name, summer)).toBe(id));

  it("맞는 말이 없으면 겨울에는 겨울, 다른 계절에는 공연·불꽃", () => {
    expect(themeForFestival("광화문 마켓", winter)).toBe("winter");
    expect(themeForFestival("광화문 마켓", summer)).toBe("firework");
    expect(themeForFestival("빛고을 책잔치", summer)).toBe("firework");
  });
});
