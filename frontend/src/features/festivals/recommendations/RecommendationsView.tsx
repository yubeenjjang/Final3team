"use client";

import { RecommendationImage } from "./RecommendationImage";
import Link from "next/link";
import { ArrowLeft, CalendarDays, Home, MapPin, UsersRound } from "lucide-react";
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { BrandLogo } from "@/components/BrandLogo";
import { FestivalImagePlaceholder } from "@/components/FestivalImagePlaceholder";
import { RequireAuth } from "@/components/RequireAuth";
import { getFestivalPreferences, SCENARIO_OPTIONS, type Scenario } from "@/features/accounts/profile/api";
import { listRecommendedFestivals, type RecommendedFestivalItem } from "@/features/festivals/explore/api";
import { formatFestivalPeriod } from "@/features/festivals/explore/dday";
import { getRegionLabel } from "@/features/festivals/explore/regions";

export function RecommendationsView() {
  const [items, setItems] = useState<RecommendedFestivalItem[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "error">("loading");
  const [attempt, setAttempt] = useState(0);
  const carouselRef = useRef<HTMLDivElement>(null);
  const dragStartX = useRef(0);
  const dragStartScrollLeft = useRef(0);
  const dragged = useRef(false);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    listRecommendedFestivals({ page: 1, page_size: 5 }, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setItems(result.items.slice(0, 5));
        setLoadState("ready");
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoadState("error");
      });
    getFestivalPreferences(controller.signal)
      .then((preferences) => {
        if (!controller.signal.aborted) setScenarios(preferences.scenarios);
      })
      .catch(() => {
        if (!controller.signal.aborted) setScenarios([]);
      });
    return () => controller.abort();
  }, [attempt]);

  const hasRecommendations = loadState === "ready" && items.length > 0;

  const preferenceLabels = SCENARIO_OPTIONS
    .filter((option) => scenarios.includes(option.value))
    .map((option) => option.tag);

  function startDrag(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType !== "mouse" || event.button !== 0) return;
    const carousel = carouselRef.current;
    if (!carousel) return;
    dragStartX.current = event.clientX;
    dragStartScrollLeft.current = carousel.scrollLeft;
    dragged.current = false;
    setDragging(true);
  }

  function moveDrag(event: ReactPointerEvent<HTMLDivElement>) {
    if (!dragging || event.pointerType !== "mouse") return;
    const carousel = carouselRef.current;
    if (!carousel) return;
    const distance = event.clientX - dragStartX.current;
    if (Math.abs(distance) > 4 && !dragged.current) {
      dragged.current = true;
      event.currentTarget.setPointerCapture?.(event.pointerId);
    }
    if (!dragged.current) return;
    carousel.scrollLeft = dragStartScrollLeft.current - distance;
    event.preventDefault();
  }

  function finishDrag(event: ReactPointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    setDragging(false);
    if (dragged.current) {
      event.currentTarget.releasePointerCapture?.(event.pointerId);
    }
  }

  return (
    <RequireAuth nextPath="/recommendations">
    <main className="min-h-dvh bg-screen-dark pb-14 pt-7 text-surface">
      <header className="flex items-center justify-between px-5">
        <Link href="/onboarding/complete" aria-label="뒤로" className="grid h-11 w-11 place-items-center rounded-chip"><ArrowLeft aria-hidden="true" /></Link>
        <BrandLogo priority className="h-9 w-auto brightness-0 invert" />
        <span className="h-11 w-11" aria-hidden="true" />
      </header>
      <section className="px-6 pt-10 text-center">
        <h1 className="whitespace-nowrap text-[clamp(20px,5.5vw,26px)] font-black leading-tight">
          {hasRecommendations ? <>취향에 맞는 <span className="text-brand">축제</span>를 찾았어요!</> : "맞춤 축제 추천"}
        </h1>
        {hasRecommendations && <p className="mt-4 text-base text-surface/75">선택한 취향을 바탕으로 추천해드려요.</p>}
        <div className="mt-5 flex flex-wrap justify-center gap-3">
          {preferenceLabels.map((label, index) => (
            <span key={label} className={`rounded-chip px-4 py-2 text-sm font-bold ${index === 0 ? "border-2 border-brand" : "border border-surface/70"}`}>
              {index === 0 ? "♡ " : ""}{label}
            </span>
          ))}
        </div>
      </section>

      {loadState === "loading" ? (
        <div role="status" aria-label="추천 축제 불러오는 중" className="mx-10 mt-8 h-[500px] animate-pulse rounded-panel bg-surface/10" />
      ) : loadState === "error" ? (
        <div className="mx-10 mt-8 space-y-3 rounded-panel border border-surface/30 px-5 py-10 text-center">
          <p role="alert" className="font-bold">추천 축제를 불러오지 못했어요.</p>
          <button type="button" className="rounded-chip bg-brand px-4 py-2 text-sm font-bold text-surface"
            onClick={() => {
              setLoadState("loading");
              setAttempt((value) => value + 1);
            }}>
            다시 시도
          </button>
        </div>
      ) : !hasRecommendations ? (
        <div className="mx-10 mt-8 space-y-3 rounded-panel border border-surface/30 px-5 py-10 text-center">
          <p role="status" className="font-bold">선택한 취향에 맞는 축제가 없어요.</p>
          <Link href="/festivals/all" className="text-sm font-bold text-surface underline">전체 축제 보기</Link>
        </div>
      ) : (
        <div
          ref={carouselRef}
          className={`no-scrollbar mt-8 flex touch-pan-x gap-4 overflow-x-auto px-[42px] pb-5 select-none ${dragging ? "cursor-grabbing snap-none" : "cursor-grab snap-x snap-mandatory"}`}
          onPointerDown={startDrag}
          onPointerMove={moveDrag}
          onPointerUp={finishDrag}
          onPointerCancel={finishDrag}
          onDragStart={(event) => event.preventDefault()}
          onClickCapture={(event) => {
            if (!dragged.current) return;
            event.preventDefault();
            event.stopPropagation();
            dragged.current = false;
          }}
        >
          {items.map((item) => (
            <article key={item.festival_id} className="relative h-[500px] w-[310px] shrink-0 snap-center overflow-hidden rounded-[28px] border-[3px] border-surface bg-screen-dark shadow-xl">
              <div className="absolute inset-0">
                {item.image_url || item.thumbnail_url ? <RecommendationImage key={item.image_url || item.thumbnail_url} src={(item.image_url || item.thumbnail_url)!} /> : <FestivalImagePlaceholder />}
              </div>
              <div className="absolute inset-0 bg-gradient-to-t from-screen-dark via-transparent to-transparent" />
              <span className="absolute left-4 top-4 inline-flex items-center gap-2 rounded-chip bg-brand px-4 py-2 text-sm font-extrabold"><UsersRound className="h-5 w-5" aria-hidden="true" /> 취향 맞춤 추천</span>
              <div className="absolute inset-x-0 bottom-0 p-5">
                <h2 className="text-[28px] font-black leading-tight">{item.name}</h2>
                {(item.image_url || item.thumbnail_url) && item.image_credit?.trim() && <p className="mt-2 text-xs text-surface/80">사진 출처: {item.image_credit}</p>}
                <p className="mt-3 flex items-center gap-2 text-sm"><CalendarDays className="h-5 w-5" aria-hidden="true" /> {formatFestivalPeriod(item.start_date, item.end_date)}</p>
                <p className="mt-1 flex items-center gap-2 text-sm"><MapPin className="h-5 w-5" aria-hidden="true" /> {getRegionLabel(item.region_code)}</p>
                <Link href={`/festivals/${item.festival_id}`} className="mt-5 flex min-h-14 items-center justify-center rounded-card-lg bg-brand text-lg font-extrabold">축제 상세보기 →</Link>
              </div>
            </article>
          ))}
        </div>
      )}
      {hasRecommendations && <p className="mx-10 mt-6 rounded-chip border border-surface/60 px-5 py-3 text-center text-sm text-surface/80">↔ 좌우로 넘겨 다른 추천 축제도 확인해보세요!</p>}
      <Link
        href="/"
        className="mx-10 mt-4 flex min-h-14 items-center justify-center gap-2 rounded-card-lg bg-surface px-5 text-base font-extrabold text-ink transition-opacity hover:opacity-90"
      >
        <Home className="h-5 w-5 text-brand" aria-hidden="true" />
        메인페이지로 가기
      </Link>
    </main>
    </RequireAuth>
  );
}
