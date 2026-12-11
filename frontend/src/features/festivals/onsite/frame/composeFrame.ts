import { readableTextColor } from "../shared/canvasExport";

export const FRAME_WIDTH = 1080;
export const FRAME_HEIGHT = 1350;
const BORDER = 44;
const PHOTO_HEIGHT = 1040;

export interface FrameText {
  color: string; // 찍는 순간의 응원봉 색
  title: string; // 축제 이름
  place: string | null; // 장소(없으면 줄을 뺀다)
  stamp: string; // 촬영 날짜·시각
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

export function composeFrame(
  photo: CanvasImageSource & { width: number; height: number },
  text: FrameText,
  fontFamily: string,
): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = FRAME_WIDTH;
  canvas.height = FRAME_HEIGHT;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("이 브라우저는 사진 합성을 지원하지 않아요.");

  ctx.fillStyle = text.color;
  ctx.fillRect(0, 0, FRAME_WIDTH, FRAME_HEIGHT);

  const boxW = FRAME_WIDTH - BORDER * 2;
  const { sx, sy, sw, sh } = coverRect(photo.width, photo.height, boxW, PHOTO_HEIGHT);
  ctx.drawImage(photo, sx, sy, sw, sh, BORDER, BORDER, boxW, PHOTO_HEIGHT);

  const ink = readableTextColor(text.color);
  const textTop = BORDER + PHOTO_HEIGHT + 40;
  ctx.fillStyle = ink;
  ctx.textBaseline = "top";
  ctx.font = `900 60px ${fontFamily}`;
  ctx.fillText(fitText(ctx, text.title, boxW), BORDER, textTop);
  ctx.font = `600 34px ${fontFamily}`;
  const meta = [text.place, text.stamp].filter(Boolean).join(" · ");
  ctx.fillText(fitText(ctx, meta, boxW - 180), BORDER, textTop + 88);
  ctx.font = `900 34px ${fontFamily}`;
  ctx.textAlign = "right";
  ctx.fillText("놀다가", FRAME_WIDTH - BORDER, textTop + 88);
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
