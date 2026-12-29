import { drawBrandLogo, loadBrandLogo } from "../shared/brandLogo";
import { canvasToBlob } from "../shared/canvasExport";
import { FRAME, type FrameTheme } from "./frameThemes";

export interface CutsText {
  theme: FrameTheme;
  title: string; // 축제 이름
  date: string;
}

/** 프레임 그림(뒤·앞)과 앱 로고 */
export interface FrameArt {
  back: CanvasImageSource;
  front: CanvasImageSource;
  logo: HTMLImageElement | null;
}

type Drawable = CanvasImageSource & { width: number; height: number };

/** 저장 이미지는 프레임 좌표의 3배(1320×1980)로 그린다. */
const SCALE = 3;
/** 사진 저장 크기(긴 변). 완성 이미지의 한 칸보다 크고, 기기 저장 공간은 적게 쓴다. */
const MAX_CUT_SIDE = 1280;

/** 사진을 가로·세로 비율을 지키며 칸을 꽉 채우도록(cover) 그릴 위치를 계산한다. */
export function coverRect(srcW: number, srcH: number, boxW: number, boxH: number) {
  const scale = Math.max(boxW / srcW, boxH / srcH);
  const sw = boxW / scale;
  const sh = boxH / scale;
  return { sx: (srcW - sw) / 2, sy: (srcH - sh) / 2, sw, sh };
}

/** 사진 파일을 세로·가로 방향(EXIF)을 반영해 읽는다. */
export async function loadPhoto(file: Blob): Promise<ImageBitmap> {
  try {
    return await createImageBitmap(file, { imageOrientation: "from-image" } as ImageBitmapOptions);
  } catch {
    return createImageBitmap(file);
  }
}

function fitText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let cut = text;
  while (cut.length > 1 && ctx.measureText(`${cut}…`).width > maxWidth) cut = cut.slice(0, -1);
  return `${cut}…`;
}

function drawCover(ctx: CanvasRenderingContext2D, photo: Drawable, x: number, y: number, w: number, h: number) {
  const { sx, sy, sw, sh } = coverRect(photo.width, photo.height, w, h);
  ctx.drawImage(photo, sx, sy, sw, sh, x, y, w, h);
}

/** 찍은 사진을 저장하기 좋은 크기의 JPEG로 줄인다. */
export function shrinkPhoto(photo: Drawable): Promise<Blob> {
  const scale = Math.min(1, MAX_CUT_SIDE / Math.max(photo.width, photo.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(photo.width * scale);
  canvas.height = Math.round(photo.height * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("이 브라우저는 사진 합성을 지원하지 않아요.");
  ctx.drawImage(photo, 0, 0, canvas.width, canvas.height);
  return canvasToBlob(canvas);
}

export async function loadFrameArt(theme: FrameTheme): Promise<FrameArt> {
  const load = async (src: string) => {
    const image = new Image();
    image.src = src;
    await image.decode();
    return image;
  };
  const [back, front, logo] = await Promise.all([load(theme.back), load(theme.front), loadBrandLogo(theme.footer)]);
  return { back, front, logo };
}

/** 뒤 그림 → 사진 네 장 → 앞 그림 → 축제 이름·날짜·로고 순서로 그린다. */
export function composeCuts(photos: readonly Drawable[], text: CutsText, fontFamily: string, art: FrameArt): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = FRAME.width * SCALE;
  canvas.height = FRAME.height * SCALE;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("이 브라우저는 사진 합성을 지원하지 않아요.");
  ctx.scale(SCALE, SCALE);
  ctx.drawImage(art.back, 0, 0, FRAME.width, FRAME.height);
  FRAME.cells.forEach((cell, i) => drawCover(ctx, photos[i], cell.x, cell.y, cell.w, cell.h));
  ctx.drawImage(art.front, 0, 0, FRAME.width, FRAME.height);

  const { ink } = text.theme;
  ctx.fillStyle = ink;
  ctx.textBaseline = "top";
  ctx.font = `900 ${FRAME.title.size}px ${fontFamily}`;
  ctx.fillText(fitText(ctx, text.title, FRAME.width - FRAME.pad * 2), FRAME.pad, FRAME.title.top);
  ctx.font = `800 ${FRAME.date.size}px ${fontFamily}`;
  ctx.fillText(text.date, FRAME.pad, FRAME.date.top);
  drawBrandLogo(ctx, art.logo, { right: FRAME.width - FRAME.pad, ...FRAME.logo, color: ink, fontFamily });
  return canvas;
}

/** 서버 시각 기준 한국 시간 "2026.12.20 19:42". */
export function formatStamp(serverNowMs: number): string {
  const parts = new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(new Date(serverNowMs));
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}.${get("month")}.${get("day")} ${get("hour")}:${get("minute")}`;
}
