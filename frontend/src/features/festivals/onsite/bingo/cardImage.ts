import { drawBrandLogo } from "../shared/brandLogo";
import type { BingoCard, BingoCell } from "./api";
import { bestCellTitle } from "./bestCell";

const W = 1080;
const H = 1350;
export const CARD_BG = "#2C2A3E";
const ACCENT = "#F74F85";
const INK = "#FFFFFF";
const SUB = "#C9C5DA";
const CELL = "#5A5670";

/** 오늘의 축제 카드를 이미지로 그린다. 서버로 보내지 않고 기기에 저장한다. */
export function drawCardImage(
  card: BingoCard, fontFamily: string, best: BingoCell | null = null, logo: HTMLImageElement | null = null,
): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("이 브라우저는 카드 저장을 지원하지 않아요.");
  ctx.fillStyle = CARD_BG;
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = ACCENT;
  ctx.fillRect(0, 0, W, 24);

  ctx.textBaseline = "top";
  ctx.fillStyle = SUB;
  ctx.font = `700 36px ${fontFamily}`;
  ctx.fillText("오늘의 축제 카드", 80, 110);
  ctx.fillStyle = INK;
  ctx.font = `900 72px ${fontFamily}`;
  wrap(ctx, card.festival_name, 80, 170, W - 160, 88, 2);
  ctx.fillStyle = SUB;
  ctx.font = `600 38px ${fontFamily}`;
  ctx.fillText(card.date, 80, 370);

  if (card.done >= 9) drawComplete(ctx, card, fontFamily, best);
  else drawStats(ctx, card, fontFamily);

  drawBrandLogo(ctx, logo, { right: W - 80, centerY: H - 90, height: 72, color: SUB, fontFamily });
  return canvas;
}

function drawStats(ctx: CanvasRenderingContext2D, card: BingoCard, fontFamily: string) {
  const stats: [string, string][] = [
    [`${card.done}/9`, "미션"],
    [String(card.lines), "빙고 줄"],
    [String(card.people), "함께한 사람"],
  ];
  stats.forEach(([value, label], i) => {
    const x = 80 + i * 310;
    ctx.fillStyle = ACCENT;
    ctx.font = `900 120px ${fontFamily}`;
    ctx.fillText(value, x, 520);
    ctx.fillStyle = SUB;
    ctx.font = `700 36px ${fontFamily}`;
    ctx.fillText(label, x, 660);
  });

  ctx.fillStyle = INK;
  ctx.font = `800 52px ${fontFamily}`;
  wrap(ctx, `“${card.phrase}”`, 80, 860, W - 160, 72, 3);
}

/** 9칸 완주 카드: 고른 칸의 제목과 작은 빙고판. 고르지 않았으면 모든 칸을 강조한다. */
function drawComplete(ctx: CanvasRenderingContext2D, card: BingoCard, fontFamily: string, best: BingoCell | null) {
  ctx.fillStyle = INK;
  ctx.font = `900 92px ${fontFamily}`;
  wrap(ctx, best ? bestCellTitle(best) : card.phrase, 80, 490, W - 160, 116, 3);

  ctx.fillStyle = SUB;
  ctx.font = `700 36px ${fontFamily}`;
  ctx.fillText(best ? "오늘의 최고 한 칸" : "오늘의 빙고", 80, 930);
  ctx.fillStyle = INK;
  ctx.font = `800 46px ${fontFamily}`;
  wrap(ctx, best ? best.label : "9칸 완주", 80, 985, 520, 62, 2);
  if (card.people > 1) {
    ctx.fillStyle = SUB;
    ctx.font = `600 34px ${fontFamily}`;
    ctx.fillText(`${card.people}명이 함께했어요`, 80, 1125);
  }

  for (let no = 0; no < 9; no += 1) {
    ctx.fillStyle = !best || best.no === no ? ACCENT : CELL;
    ctx.fillRect(670 + (no % 3) * 114, 860 + Math.floor(no / 3) * 114, 102, 102);
  }
}

function wrap(ctx: CanvasRenderingContext2D, text: string, x: number, y: number, width: number, lineHeight: number, maxLines: number) {
  const lines: string[] = [];
  let line = "";
  for (const char of text) {
    if (ctx.measureText(line + char).width > width && line) {
      lines.push(line);
      line = char;
    } else {
      line += char;
    }
  }
  if (line) lines.push(line);
  lines.slice(0, maxLines).forEach((value, i) => {
    const last = i === maxLines - 1 && lines.length > maxLines;
    ctx.fillText(last ? `${value.slice(0, -1)}…` : value, x, y + i * lineHeight);
  });
}
