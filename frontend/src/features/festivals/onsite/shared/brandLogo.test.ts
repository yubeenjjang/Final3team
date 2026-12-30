import { describe, expect, it, vi } from "vitest";

import { FRAME_THEMES } from "../frame/frameThemes";
import { LOGO_ON_DARK, LOGO_ON_LIGHT, brandLogoSrc, drawBrandLogo } from "./brandLogo";

const place = { right: 900, centerY: 100, height: 60, color: "#FFFFFF", fontFamily: "sans-serif" };
const context = () => ({
  drawImage: vi.fn(), fillText: vi.fn(), save: vi.fn(), restore: vi.fn(),
}) as unknown as CanvasRenderingContext2D;

describe("카드·네컷 로고", () => {
  it("어두운 프레임에는 흰 글자 로고, 밝은 프레임에는 검은 글자 로고를 쓴다", () => {
    const byName = Object.fromEntries(FRAME_THEMES.map((t) => [t.id, brandLogoSrc(t.footer)]));
    expect(byName).toEqual({ winter: LOGO_ON_LIGHT, lantern: LOGO_ON_DARK, food: LOGO_ON_LIGHT, firework: LOGO_ON_DARK });
  });

  it("비율을 지켜 오른쪽 끝에 맞춘다", () => {
    const ctx = context();
    const logo = { naturalWidth: 500, naturalHeight: 100 } as HTMLImageElement;
    drawBrandLogo(ctx, logo, place);
    expect(ctx.drawImage).toHaveBeenCalledWith(logo, 600, 70, 300, 60);
    expect(ctx.fillText).not.toHaveBeenCalled();
  });

  it("로고를 못 읽으면 이름을 글자로 적는다", () => {
    const ctx = context();
    drawBrandLogo(ctx, null, place);
    expect(ctx.fillText).toHaveBeenCalledWith("놀다가", 900, 100);
  });
});
