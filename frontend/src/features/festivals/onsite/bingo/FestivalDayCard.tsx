"use client";

import Image from "next/image";
import Link from "next/link";
import { useState } from "react";

import { LOGO_ON_DARK, loadBrandLogo } from "../shared/brandLogo";
import { canShareFiles, canvasToBlob, downloadBlob, fontsReady, shareBlob } from "../shared/canvasExport";
import type { BingoCard, BingoCell } from "./api";
import { bestCellTitle } from "./bestCell";
import { fourCutHref, returnRouteHref } from "./bingoLines";
import { CARD_BG, drawCardImage } from "./cardImage";
import { NextFestivals } from "./NextFestivals";

export function FestivalDayCard({
  card, best = null, edit, busy = false, onEdit, onRepick,
}: {
  card: BingoCard;
  /** 9칸 완주 뒤 고른 "오늘의 최고 한 칸" */
  best?: BingoCell | null;
  /** playing: 진행 중인 판으로 돌아가기, reopen: 마무리 취소, expired: 만든 날이 지나 고칠 수 없음 */
  edit?: "playing" | "reopen" | "expired";
  busy?: boolean;
  onEdit?: () => void;
  onRepick?: () => void;
}) {
  const complete = card.done >= 9;
  const title = best ? bestCellTitle(best) : card.phrase;
  const [notice, setNotice] = useState<string | null>(null);
  const [shareable] = useState(canShareFiles);
  const filename = `noldaga-card-${card.board_id}.png`;

  const makeImage = async () => {
    await fontsReady();
    const logo = await loadBrandLogo(CARD_BG);
    return canvasToBlob(drawCardImage(card, getComputedStyle(document.body).fontFamily, best, logo), "image/png");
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

  const logo = <Image src={LOGO_ON_DARK} alt="NOLDAGA" width={959} height={168} unoptimized className="h-6 w-auto" />;

  return (
    <section aria-label="오늘의 축제 카드" className="space-y-4">
      {edit === "expired" ? (
        <p className="break-keep rounded-card bg-surface-muted px-4 py-3 text-sm leading-6">
          <b className="block font-extrabold">지난 카드예요</b>빙고판은 만든 날에만 고칠 수 있어요.
        </p>
      ) : null}
      {onRepick || edit === "playing" || edit === "reopen" ? (
        <div className="flex items-center justify-between gap-3 text-sm font-extrabold">
          {edit === "playing" || edit === "reopen" ? (
            <button type="button" disabled={busy} onClick={onEdit} className="min-h-11 disabled:opacity-60">
              {edit === "reopen" ? "‹ 빙고판 고치기" : "‹ 빙고판으로"}
            </button>
          ) : null}
          {onRepick ? (
            <button type="button" disabled={busy} onClick={onRepick} className="ml-auto min-h-11 disabled:opacity-60">한 칸 다시 고르기</button>
          ) : null}
        </div>
      ) : null}
      {complete ? (
        <div className="space-y-6 rounded-card-lg bg-ink p-6 text-surface shadow-card">
          {logo}
          <div className="space-y-2">
            <p className="text-sm font-bold opacity-80">{card.festival_name} · {card.date}</p>
            <h2 className="break-keep text-[30px] font-black leading-10">{title}</h2>
          </div>
          <div className="flex items-end justify-between gap-4">
            <p className="text-sm">
              {best ? "오늘의 최고 한 칸" : "오늘의 빙고"}
              <b className="block break-keep text-base font-extrabold">{best ? best.label : "9칸 완주"}</b>
              {card.people > 1 ? <span className="mt-1 block text-xs opacity-80">{card.people}명이 함께했어요</span> : null}
            </p>
            <div aria-hidden="true" className="grid w-[102px] shrink-0 grid-cols-3 gap-1.5">
              {Array.from({ length: 9 }, (_, no) => (
                <span key={no} className={`h-[30px] rounded-md ${!best || best.no === no ? "bg-brand" : "bg-surface/25"}`} />
              ))}
            </div>
          </div>
        </div>
      ) : (
      <div className="space-y-5 rounded-card-lg bg-ink p-6 text-surface shadow-card">
        {logo}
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
        <p className="text-lg font-extrabold">“{title}”</p>
      </div>
      )}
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
      {complete && edit !== "expired" ? (
        <Link
          href={fourCutHref(card.festival_id, card.board_id)}
          className="flex min-h-12 items-center justify-center rounded-chip bg-ink px-4 text-sm font-extrabold text-surface"
        >
          숨은 네컷 찍기
        </Link>
      ) : null}
      {!complete && (edit === "playing" || edit === "reopen") ? (
        <p className="break-keep text-center text-xs leading-5 text-muted">
          {edit === "reopen" ? "오늘 안에는 다시 열어 고칠 수 있어요." : "아직 빙고가 진행 중이에요."}<br />
          {edit === "reopen" ? "이미 저장한 이미지는 바뀌지 않아요." : "칸을 더 채우면 카드도 바뀌어요."}
        </p>
      ) : null}
      {complete ? <NextFestivals festivalId={card.festival_id} /> : null}
    </section>
  );
}
