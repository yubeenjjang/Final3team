import { drawBrandLogo } from "../shared/brandLogo";
import { canvasToBlob, readableTextColor } from "../shared/canvasExport";

export type CutShape = "strip" | "square";

export interface CutsText {
  paper: string; // 종이 색
  shape: CutShape;
  title: string; // 축제 이름
  date: string;
}

type Drawable = CanvasImageSource & { width: number; height: number };

const PAD = 60;
const GAP = 40;
const FOOTER = 220;
/** 사진 저장 크기(긴 변). 완성 이미지의 한 칸보다 크고, 기기 저장 공간은 적게 쓴다. */
const MAX_CUT_SIDE = 1280;

/** 세로 띠는 가로 사진 4장을 한 줄로, 네모는 세로 사진을 2×2로 놓는다. */
export function cutsLayout(shape: CutShape) {
  const [cols, w, h] = shape === "strip" ? [1, 840, 588] : [2, 660, 880];
  const rows = 4 / cols;
  return {
    width: PAD * 2 + cols * w + (cols - 1) * GAP,
    height: PAD + rows * h + (rows - 1) * GAP + FOOTER,
    cells: Array.from({ length: 4 }, (_, i) => ({
      x: PAD + (i % cols) * (w + GAP), y: PAD + Math.floor(i / cols) * (h + GAP), w, h,
    })),
  };
}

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

/** 네 장을 종이 한 장에 놓고 아래에 축제 이름·날짜·앱 로고를 넣는다. */
export function composeCuts(
  photos: readonly Drawable[], text: CutsText, fontFamily: string, logo: HTMLImageElement | null = null,
): HTMLCanvasElement {
  const { width, height, cells } = cutsLayout(text.shape);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("이 브라우저는 사진 합성을 지원하지 않아요.");
  ctx.fillStyle = text.paper;
  ctx.fillRect(0, 0, width, height);
  cells.forEach((cell, i) => drawCover(ctx, photos[i], cell.x, cell.y, cell.w, cell.h));

  const top = height - FOOTER + 36;
  const ink = readableTextColor(text.paper);
  ctx.fillStyle = ink;
  ctx.textBaseline = "top";
  ctx.font = `900 60px ${fontFamily}`;
  ctx.fillText(fitText(ctx, text.title, width - PAD * 2), PAD, top);
  ctx.font = `700 38px ${fontFamily}`;
  ctx.fillText(text.date, PAD, top + 88);
  drawBrandLogo(ctx, logo, { right: width - PAD, centerY: top + 108, height: 64, color: ink, fontFamily });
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
