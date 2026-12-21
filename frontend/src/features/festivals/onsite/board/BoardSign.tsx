import type { CSSProperties } from "react";

import { GAP_EM, marquee } from "./boardOptions";

const SIGN_CSS = `
@keyframes board-run{from{transform:translateX(0)}to{transform:translateX(var(--board-shift))}}
.board-run{animation:board-run var(--board-time) linear infinite}
`;

/** LED 점 글자 전광판. 크기는 부모가 주는 --board-w·--board-h를 따른다. 깜빡임 없이 흐르거나 멈춰 있다. */
export function BoardSign({ text, ground, ink, run, dot }: { text: string; ground: string; ink: string; run: boolean; dot: number }) {
  const { copies, durationSec } = marquee(text);
  const style = {
    color: ink,
    fontFamily: "var(--font-board), 'Pretendard Variable', sans-serif",
    // 멈춘 문구는 잘리지 않게 글자 수에 맞춰 줄인다.
    fontSize: run ? "calc(var(--board-h) * 0.66)" : `min(calc(var(--board-h) * 0.66), calc(var(--board-w) * 0.94 / ${Math.max(text.length, 1)}))`,
    "--board-shift": `${-100 / copies}%`,
    "--board-time": `${durationSec}s`,
  } as CSSProperties;
  return (
    <div
      role="img"
      aria-label={text}
      className={`absolute inset-0 flex items-center overflow-hidden ${run ? "justify-start" : "justify-center"}`}
      style={{ backgroundColor: ground }}
    >
      <style>{SIGN_CSS}</style>
      <div className={`flex w-max shrink-0 whitespace-pre leading-none ${run ? "board-run" : ""}`} style={style}>
        {run ? Array.from({ length: copies }, (_, i) => <span key={i} style={{ paddingRight: `${GAP_EM}em` }}>{text}</span>) : <span>{text}</span>}
      </div>
      <div
        className="pointer-events-none absolute inset-0"
        style={{
          backgroundImage: `radial-gradient(circle at center, transparent 0 ${dot * 0.36}px, ${ground} ${dot * 0.45}px)`,
          backgroundSize: `${dot}px ${dot}px`,
        }}
      />
    </div>
  );
}
