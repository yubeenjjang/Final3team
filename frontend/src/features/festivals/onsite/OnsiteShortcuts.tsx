"use client";

import Link from "next/link";
import { Camera, ChevronRight, Grid3x3, Lightbulb } from "lucide-react";
import { useEffect, useState } from "react";
import { getMyBingo, type BingoBoard } from "./bingo/api";

/**
 * 진행 중인 축제 상세 맨 위의 "지금 축제장에서 즐기기" 바로가기 줄.
 * 내리지 않아도 빙고·응원봉·포토 프레임에 바로 들어가게 한다.
 * 하던 빙고판이 있으면 "5/9 · 이어하기"로 그 판을 바로 열고, 아래 버튼으로 현장 모드에 들어간다.
 */
export function OnsiteShortcuts({ festivalId }: { festivalId: string }) {
  const [board, setBoard] = useState<BingoBoard | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    // A91: 다른 기기에서 하던 판도 보인다. 로그인 전이거나 실패하면 그냥 "시작"으로 둔다.
    getMyBingo(festivalId, controller.signal)
      .then((res) => setBoard(res.boards[0] ?? null))
      .catch(() => undefined);
    return () => controller.abort();
  }, [festivalId]);

  const base = `/festivals/${encodeURIComponent(festivalId)}`;
  const active = board?.status === "active";
  const bingoHref = board ? `${base}/bingo?board=${encodeURIComponent(board.board_id)}` : `${base}/bingo`;
  const bingoSub = !board ? "미션 9칸 시작" : active ? `${board.done}/9 · 이어하기` : "오늘의 카드 보기";

  const tile =
    "flex min-h-24 flex-col justify-between gap-2 rounded-card p-3 text-ink transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

  return (
    <section aria-labelledby="onsite-shortcuts-heading" className="space-y-2.5 rounded-card-lg bg-ink p-3.5">
      <h2 id="onsite-shortcuts-heading" className="text-sm font-black text-surface">
        지금 축제장에서 즐기기
      </h2>
      <div className="grid grid-cols-3 gap-2">
        <Link href={bingoHref} className={`${tile} bg-brand-soft hover:bg-surface`}>
          <Grid3x3 className="h-6 w-6 text-brand" aria-hidden="true" />
          <span>
            <span className="block text-sm font-black">축제 빙고</span>
            <span className="block text-[11px] font-bold text-ink/75">{bingoSub}</span>
          </span>
        </Link>
        <Link href={`${base}/glow`} className={`${tile} bg-surface hover:bg-brand-soft`}>
          <Lightbulb className="h-6 w-6 text-brand" aria-hidden="true" />
          <span>
            <span className="block text-sm font-black">응원봉</span>
            <span className="block text-[11px] font-bold text-ink/75">같이 빛나기</span>
          </span>
        </Link>
        <Link href={`${base}/glow`} className={`${tile} bg-surface hover:bg-brand-soft`}>
          <Camera className="h-6 w-6 text-brand" aria-hidden="true" />
          <span>
            <span className="block text-sm font-black">포토 프레임</span>
            <span className="block text-[11px] font-bold text-ink/75">켜고 [찍기]</span>
          </span>
        </Link>
      </div>
      <Link
        href={`${base}/live`}
        className="flex min-h-11 items-center justify-between rounded-card bg-surface/10 px-3.5 text-sm font-black text-surface hover:bg-surface/15"
      >
        현장 모드 열기
        <ChevronRight className="h-4 w-4" aria-hidden="true" />
      </Link>
    </section>
  );
}
