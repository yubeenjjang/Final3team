"use client";

import { useEffect, useState, type CSSProperties } from "react";

import { OnsiteGate, OnsiteHeading } from "../OnsiteGate";
import { BOARD_COLORS, MAX_LENGTH, MIN_CONTRAST, PALETTE, PHRASES, contrastRatio } from "./boardOptions";
import { BoardSign } from "./BoardSign";

/** 세로로 든 휴대폰에서는 화면을 90도 돌려 그린다. 회전 잠금을 켠 휴대폰·아이폰에서도 옆으로 눕히면 가로로 보인다. */
const STAGE_CSS = `
.board-stage{--board-w:100dvw;--board-h:100dvh;position:absolute;left:50%;top:50%;width:var(--board-w);height:var(--board-h);transform:translate(-50%,-50%)}
@media (orientation: portrait){.board-stage{--board-w:100dvh;--board-h:100dvw;transform:translate(-50%,-50%) rotate(90deg)}}
`;

interface BoardColor {
  ground: string;
  ink: string;
}

export function CheerBoardView({ festivalId }: { festivalId: string }) {
  return (
    <OnsiteGate festivalId={festivalId} title="전광판">
      {() => <CheerBoard festivalId={festivalId} />}
    </OnsiteGate>
  );
}

/** 문구를 휴대폰 화면에 크게 띄운다. 문구는 기기 안에서만 쓰고 서버로 보내지 않는다. */
function CheerBoard({ festivalId }: { festivalId: string }) {
  const [text, setText] = useState<string>(PHRASES[0]);
  const [preset, setPreset] = useState(0);
  /** 직접 고른 색. 미리 정한 색으로 바꿔도 기억해 둔다. */
  const [custom, setCustom] = useState<BoardColor | null>(null);
  const [customOn, setCustomOn] = useState(false);
  // 움직임 줄이기 설정이면 멈춘 문구로 시작한다(직접 고르면 흐르게 할 수 있다).
  const [run, setRun] = useState(() => !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  const [on, setOn] = useState(false);
  const color: BoardColor = customOn && custom ? custom : BOARD_COLORS[preset];
  const phrase = text.trim();

  const openCustom = () => {
    // 처음에는 지금 보이는 색에서 시작한다.
    if (!custom) setCustom({ ground: color.ground, ink: color.ink });
    setCustomOn(true);
  };

  const turnOn = () => {
    // 전체 화면은 버튼을 누른 순간에만 허용된다. 지원하지 않는 기기(아이폰)는 브라우저 안에서 꽉 채운다.
    void document.documentElement.requestFullscreen?.().catch(() => undefined);
    setOn(true);
  };

  const turnOff = () => {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    setOn(false);
  };

  if (on) {
    return <BoardStage text={phrase} ground={color.ground} ink={color.ink} run={run} onToggleRun={() => setRun(!run)} onClose={turnOff} />;
  }

  const option = (selected: boolean) =>
    `min-h-11 rounded-control border-2 text-sm font-extrabold text-ink ${selected ? "border-brand bg-brand-soft" : "border-line-light bg-surface"}`;

  return (
    <div className="mx-auto max-w-md space-y-4 px-4 py-3 pb-6">
      <OnsiteHeading festivalId={festivalId} title="전광판" sub="폰을 높이 들면 멀리서도 보여요" />
      <div className="relative h-36 overflow-hidden rounded-card" style={{ "--board-w": "min(100vw - 32px, 358px)", "--board-h": "144px" } as CSSProperties}>
        <BoardSign text={phrase || "문구를 써 주세요"} ground={color.ground} ink={color.ink} run={run} dot={4} />
      </div>

      <section className="space-y-2">
        <h2 className="text-sm font-extrabold text-ink">문구</h2>
        <div className="grid grid-cols-3 gap-2">
          {PHRASES.map((p) => (
            <button key={p} type="button" aria-pressed={text === p} onClick={() => setText(p)} className={option(text === p)}>{p}</button>
          ))}
        </div>
        <label className="flex min-h-12 items-center gap-2.5 rounded-control border border-line-strong px-3.5 focus-within:border-brand">
          <span className="shrink-0 text-[13px] font-bold text-muted">직접 쓰기</span>
          <input
            type="text"
            value={text}
            maxLength={MAX_LENGTH}
            onChange={(event) => setText(event.target.value)}
            className="min-w-0 flex-1 bg-transparent text-base font-bold text-ink outline-none"
          />
          <span className="text-xs font-bold text-muted" aria-hidden="true">{text.length}/{MAX_LENGTH}</span>
        </label>
      </section>

      <div className="grid grid-cols-[200px_minmax(0,1fr)] gap-4">
        <section className="space-y-2">
          <h2 className="text-sm font-extrabold text-ink">색</h2>
          <div className="flex gap-2">
            {BOARD_COLORS.map((c, i) => (
              <button
                key={c.name}
                type="button"
                aria-label={c.name}
                aria-pressed={!customOn && i === preset}
                onClick={() => {
                  setPreset(i);
                  setCustomOn(false);
                }}
                className={`h-11 w-11 rounded-control border-2 border-surface text-lg font-black ring-2 ${!customOn && i === preset ? "ring-brand" : "ring-line-light"}`}
                style={{ backgroundColor: c.ground, color: c.ink }}
              >
                가
              </button>
            ))}
            <button
              type="button"
              aria-label="색 직접 고르기"
              aria-pressed={customOn}
              aria-expanded={customOn}
              onClick={openCustom}
              className={`h-11 w-11 rounded-control border-2 border-surface text-[13px] font-black ring-2 ${customOn ? "ring-brand" : "ring-line-light"} ${custom ? "" : "bg-surface-muted text-ink"}`}
              style={custom ? { backgroundColor: custom.ground, color: custom.ink } : undefined}
            >
              직접
            </button>
          </div>
        </section>
        <section className="space-y-2">
          <h2 className="text-sm font-extrabold text-ink">움직임</h2>
          <div className="grid grid-cols-2 gap-2">
            <button type="button" aria-pressed={run} onClick={() => setRun(true)} className={option(run)}>흐르기</button>
            <button type="button" aria-pressed={!run} onClick={() => setRun(false)} className={option(!run)}>고정</button>
          </div>
        </section>
      </div>

      {customOn && custom ? (
        <div className="space-y-3 rounded-card border border-line-light bg-surface-muted p-3">
          <ColorPicker label="바탕색" value={custom.ground} onChange={(ground) => setCustom({ ...custom, ground })} />
          <ColorPicker label="글자색" value={custom.ink} onChange={(ink) => setCustom({ ...custom, ink })} />
          {contrastRatio(custom.ground, custom.ink) < MIN_CONTRAST ? (
            <p role="status" className="text-xs font-bold text-ink">바탕색과 글자색이 비슷해서 멀리서 잘 안 보여요.</p>
          ) : null}
        </div>
      ) : null}

      <button
        type="button"
        onClick={turnOn}
        disabled={!phrase}
        className="min-h-14 w-full rounded-chip bg-brand px-4 text-lg font-extrabold text-surface disabled:opacity-50"
      >
        전체 화면으로 띄우기
      </button>
      <p className="text-xs font-medium leading-5 text-muted">
        문구는 이 폰에서만 보여요. 깜빡이지 않고 천천히 흘러요. 뒷사람 시야를 가리지 않게 잠깐씩 들어 주세요.
      </p>
    </div>
  );
}

function ColorPicker({ label, value, onChange }: { label: string; value: string; onChange: (hex: string) => void }) {
  const inPalette = PALETTE.some((c) => c.hex === value);
  const swatch = (selected: boolean) => `h-9 w-full rounded-control border-2 border-surface ring-2 ${selected ? "ring-brand" : "ring-line-strong"}`;
  return (
    <div role="group" aria-label={label} className="space-y-1.5">
      <p className="text-[13px] font-bold text-ink">{label}</p>
      <div className="grid grid-cols-8 gap-2">
        {PALETTE.map((c) => (
          <button
            key={c.hex}
            type="button"
            aria-label={`${label} ${c.name}`}
            aria-pressed={value === c.hex}
            onClick={() => onChange(c.hex)}
            className={swatch(value === c.hex)}
            style={{ backgroundColor: c.hex }}
          />
        ))}
        {/* 투명한 색 입력을 위에 덮어, 누르면 기기의 색 고르기 창이 열린다. */}
        <span
          className={`relative flex items-center justify-center text-lg font-black focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-ink ${swatch(!inPalette)} ${inPalette ? "bg-surface text-ink" : ""}`}
          style={inPalette ? undefined : { backgroundColor: value }}
        >
          {inPalette ? <span aria-hidden="true">+</span> : null}
          <input
            type="color"
            aria-label={`${label} 다른 색`}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
          />
        </span>
      </div>
    </div>
  );
}

function BoardStage({ text, ground, ink, run, onToggleRun, onClose }: {
  text: string; ground: string; ink: string; run: boolean; onToggleRun: () => void; onClose: () => void;
}) {
  const awake = useScreenAwake();

  useEffect(() => {
    // 전체 화면에서는 Esc가 전체 화면만 닫으므로, 전체 화면이 끝나면 전광판도 닫는다.
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    const onFullscreen = () => {
      if (!document.fullscreenElement) onClose();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFullscreen);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFullscreen);
    };
  }, [onClose]);

  const button = "min-h-11 rounded-chip bg-screen-dark px-5 text-sm font-extrabold text-surface ring-1 ring-surface/30";
  return (
    <div role="dialog" aria-modal="true" aria-label="전광판" className="fixed inset-0 z-[100] overflow-hidden" style={{ backgroundColor: ground }}>
      <style>{STAGE_CSS}</style>
      <div className="board-stage">
        <BoardSign text={text} ground={ground} ink={ink} run={run} dot={!run && text.length > 6 ? 4 : 7} />
        <div className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-3 px-8 pb-4">
          <button type="button" autoFocus onClick={onClose} className={button}>끄기</button>
          {awake === false ? (
            <span className="rounded-chip bg-screen-dark px-3 py-1.5 text-xs font-bold text-surface">화면 자동 꺼짐을 잠시 꺼 주세요</span>
          ) : null}
          <button type="button" onClick={onToggleRun} className={button}>{run ? "멈추기" : "흐르기"}</button>
        </div>
      </div>
    </div>
  );
}

/** 떠 있는 동안 화면이 꺼지지 않게 한다. 지원하지 않거나 거절되면 false. */
function useScreenAwake(): boolean | null {
  const [awake, setAwake] = useState<boolean | null>(null);
  useEffect(() => {
    let lock: WakeLockSentinel | null = null;
    let closed = false;
    const request = async () => {
      try {
        const next = await navigator.wakeLock.request("screen");
        if (closed) void next.release().catch(() => undefined);
        else {
          lock = next;
          setAwake(true);
        }
      } catch {
        if (!closed) setAwake(false);
      }
    };
    // 다른 앱에 갔다 오면 브라우저가 잠금을 풀기 때문에 다시 요청한다.
    const onVisible = () => {
      if (document.visibilityState === "visible") void request();
    };
    void request();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      closed = true;
      document.removeEventListener("visibilitychange", onVisible);
      void lock?.release().catch(() => undefined);
    };
  }, []);
  return awake;
}
