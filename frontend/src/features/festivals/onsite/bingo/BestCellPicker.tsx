"use client";

import { Check } from "lucide-react";
import { useState } from "react";

import type { BingoCell } from "./api";
import { bestCellTitle } from "./bestCell";

/** 9칸 완주 뒤: 가장 좋았던 한 칸을 골라 카드 제목을 정한다. */
export function BestCellPicker({
  cells, initial, busy, closesBoard, onBack, onDone,
}: {
  cells: BingoCell[];
  initial: number | null;
  busy: boolean;
  /** 카드를 만들면 판이 마감되는가(만든 사람이 진행 중인 판을 마무리할 때). */
  closesBoard: boolean;
  onBack?: () => void;
  onDone: (cell: number | null) => void;
}) {
  const [picked, setPicked] = useState<number | null>(initial);
  const pickedCell = cells.find((cell) => cell.no === picked);

  return (
    <section aria-labelledby="best-cell-title" className="space-y-3">
      {onBack ? (
        <button type="button" onClick={onBack} className="min-h-11 text-sm font-bold text-muted">‹ 빙고판</button>
      ) : null}
      <div>
        <p className="text-sm font-bold text-brand">9칸 완주</p>
        <h1 id="best-cell-title" className="mt-1 break-keep text-2xl font-black">오늘 가장 좋았던 한 칸은?</h1>
      </div>
      <div role="group" aria-label="최고의 한 칸 고르기" className="grid grid-cols-3 gap-2">
        {cells.map((cell) => {
          const on = cell.no === picked;
          return (
            <button
              key={cell.no}
              type="button"
              aria-pressed={on}
              aria-label={cell.label}
              onClick={() => setPicked(cell.no)}
              className={`flex min-h-[104px] flex-col justify-between rounded-card border-2 p-3 text-left transition ${
                on ? "border-brand bg-brand text-surface" : "border-line-light bg-surface text-ink hover:border-brand"
              }`}
            >
              <span className="flex h-4 w-full items-center justify-between text-[11px] font-bold">
                {cell.kind}
                {on ? <Check className="h-4 w-4" strokeWidth={3} aria-hidden="true" /> : null}
              </span>
              <span className="break-keep text-sm font-extrabold leading-snug">{cell.label}</span>
            </button>
          );
        })}
      </div>
      <p aria-live="polite" className="min-h-[52px] text-sm text-muted">
        {pickedCell ? (
          <>카드 제목<b className="mt-1 block text-xl font-black text-ink">{bestCellTitle(pickedCell)}</b></>
        ) : "한 칸을 고르면 카드 제목이 정해져요."}
      </p>
      <div className="space-y-1">
        <button
          type="button"
          disabled={busy || !pickedCell}
          onClick={() => onDone(picked)}
          className="w-full rounded-chip bg-brand px-4 py-4 text-base font-extrabold text-surface disabled:bg-line-light disabled:text-muted"
        >
          이 칸으로 카드 만들기
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onDone(null)}
          className="min-h-11 w-full text-sm font-bold text-muted disabled:opacity-60"
        >
          고르지 않고 카드 보기
        </button>
        {closesBoard ? (
          <p className="text-center text-xs text-muted">카드를 만들면 빙고판이 마감돼 칸을 더 고칠 수 없어요.</p>
        ) : null}
      </div>
    </section>
  );
}
