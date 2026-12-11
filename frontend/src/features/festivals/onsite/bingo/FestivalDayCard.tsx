"use client";

import Link from "next/link";
import { useState } from "react";

import { canShareFiles, canvasToBlob, downloadBlob, shareBlob } from "../shared/canvasExport";
import type { BingoCard } from "./api";
import { returnRouteHref } from "./bingoLines";
import { drawCardImage } from "./cardImage";

export function FestivalDayCard({ card }: { card: BingoCard }) {
  const [notice, setNotice] = useState<string | null>(null);
  const [shareable] = useState(canShareFiles);
  const filename = `noldaga-card-${card.board_id}.png`;

  const makeImage = async () => {
    await document.fonts?.ready;
    return canvasToBlob(drawCardImage(card, getComputedStyle(document.body).fontFamily), "image/png");
  };

  const save = async () => {
    try {
      downloadBlob(await makeImage(), filename);
      setNotice("기기에 저장했어요. 다운로드 폴더(휴대폰은 파일 앱)에서 볼 수 있어요.");
    } catch {
      setNotice("이미지를 만들지 못했어요.");
    }
  };

  const share = async () => {
    try {
      if ((await shareBlob(await makeImage(), filename)) === "failed") {
        setNotice("공유하지 못했어요. [이미지 저장]으로 기기에 남겨 주세요.");
      }
    } catch {
      setNotice("이미지를 만들지 못했어요.");
    }
  };

  return (
    <section aria-label="오늘의 축제 카드" className="space-y-4">
      <div className="space-y-5 rounded-card-lg bg-ink p-6 text-surface shadow-card">
        <div className="space-y-1">
          <p className="text-xs font-bold opacity-70">오늘의 축제 카드</p>
          <h2 className="text-2xl font-black leading-tight">{card.festival_name}</h2>
          <p className="text-sm opacity-70">{card.date}</p>
        </div>
        <dl className="grid grid-cols-3 gap-3 text-center">
          <div>
            <dd className="text-3xl font-black text-brand">{card.done}/9</dd>
            <dt className="text-xs opacity-70">미션</dt>
          </div>
          <div>
            <dd className="text-3xl font-black text-brand">{card.lines}</dd>
            <dt className="text-xs opacity-70">빙고 줄</dt>
          </div>
          <div>
            <dd className="text-3xl font-black text-brand">{card.people}</dd>
            <dt className="text-xs opacity-70">함께한 사람</dt>
          </div>
        </dl>
        <p className="text-lg font-extrabold">“{card.phrase}”</p>
      </div>
      {notice ? <p role="status" className="text-center text-sm font-bold text-brand">{notice}</p> : null}
      <div className="flex gap-2">
        <Link
          href={returnRouteHref(card.festival_id)}
          className="flex-1 rounded-chip bg-brand px-4 py-3 text-center text-sm font-extrabold text-surface"
        >
          귀가 경로 보기
        </Link>
        <button
          type="button"
          onClick={() => void save()}
          className="rounded-chip border border-line-light bg-surface px-4 py-3 text-sm font-extrabold"
        >
          이미지 저장
        </button>
        {shareable ? (
          <button
            type="button"
            onClick={() => void share()}
            className="rounded-chip border border-line-light bg-surface px-4 py-3 text-sm font-extrabold"
          >
            공유
          </button>
        ) : null}
      </div>
    </section>
  );
}
