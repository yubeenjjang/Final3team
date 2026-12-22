import { readableTextColor } from "./canvasExport";

/** 여백을 잘라낸 앱 로고. 원본(brand/noldaga-logo.png)의 검은 글자는 어두운 배경에서 안 보여 흰 글자판을 따로 둔다. */
export const LOGO_ON_LIGHT = "/brand/noldaga-logo-on-light.png";
export const LOGO_ON_DARK = "/brand/noldaga-logo-on-dark.png";

export function brandLogoSrc(background: string): string {
  return readableTextColor(background) === "#FFFFFF" ? LOGO_ON_DARK : LOGO_ON_LIGHT;
}

/** 로고를 못 읽어도(오프라인 등) 카드는 만들 수 있게 null을 돌려준다. */
export async function loadBrandLogo(background: string): Promise<HTMLImageElement | null> {
  try {
    const image = new Image();
    image.src = brandLogoSrc(background);
    await image.decode();
    return image;
  } catch {
    return null;
  }
}

/** 오른쪽 끝과 세로 가운데를 맞춰 로고를 그린다. 로고가 없으면 이름을 글자로 적는다. */
export function drawBrandLogo(
  ctx: CanvasRenderingContext2D,
  logo: HTMLImageElement | null,
  { right, centerY, height, color, fontFamily }: {
    right: number; centerY: number; height: number; color: string; fontFamily: string;
  },
): void {
  if (logo) {
    const width = (logo.naturalWidth / logo.naturalHeight) * height;
    ctx.drawImage(logo, right - width, centerY - height / 2, width, height);
    return;
  }
  ctx.save();
  ctx.fillStyle = color;
  ctx.font = `900 ${Math.round(height * 0.6)}px ${fontFamily}`;
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.fillText("놀다가", right, centerY);
  ctx.restore();
}
