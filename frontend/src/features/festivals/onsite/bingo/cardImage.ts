import type { BingoCard } from "./api";

const W = 1080;
const H = 1350;
const BG = "#2C2A3E";
const ACCENT = "#F74F85";
const INK = "#FFFFFF";
const SUB = "#C9C5DA";

/** 오늘의 축제 카드를 이미지로 그린다. 서버로 보내지 않고 기기에 저장한다. */
export function drawCardImage(card: BingoCard, fontFamily: string): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("이 브라우저는 카드 저장을 지원하지 않아요.");
  ctx.fillStyle = BG;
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

  ctx.fillStyle = SUB;
  ctx.font = `900 40px ${fontFamily}`;
  ctx.textAlign = "right";
  ctx.fillText("놀다가", W - 80, H - 110);
  return canvas;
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
