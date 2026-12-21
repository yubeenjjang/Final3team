"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { FestivalCarousel } from "./FestivalCarousel";
import {
  DEFAULT_STATUSES,
  listFestivals,
  listPopularFestivals,
  listRecentFestivals,
  listRecommendedFestivals,
  type FestivalListItem,
  type ListFestivalsQuery,
} from "./api";

const POPULAR_STATUSES = DEFAULT_STATUSES as ListFestivalsQuery["status"];

export function FeaturedFestivals({
  title = "인기 축제·행사",
  status = POPULAR_STATUSES,
  moreLabel = "전체보기",
  moreHref = "/festivals/all?section=popular",
  sort,
  personalized = false,
  popular = false,
  recent = false,
}: {
  title?: string;
  status?: ListFestivalsQuery["status"];
  moreLabel?: string;
  moreHref?: string;
  sort?: ListFestivalsQuery["sort"];
  personalized?: boolean;
  popular?: boolean;
  recent?: boolean;
} = {}) {
  const [items, setItems] = useState<FestivalListItem[] | null>(null);
  const [recentFallback, setRecentFallback] = useState(false);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const request = personalized
      ? listRecommendedFestivals({ page: 1, page_size: 4 }, controller.signal)
      : popular
        ? listPopularFestivals({ page: 1, page_size: 4 }, controller.signal)
        : recent
          ? listRecentFestivals({ page: 1, page_size: 4 }, controller.signal)
          : listFestivals({ status, sort, page: 1, page_size: 4 }, controller.signal);
    request
      .then((result) => {
        if (!controller.signal.aborted) {
          setItems(result.items.slice(0, 4));
          setRecentFallback(popular && "fallback" in result && result.fallback === "recent");
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [attempt, personalized, popular, recent, sort, status]);

  return (
    <section aria-labelledby="featured-title">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 id="featured-title" className="flex items-center gap-2 text-base font-extrabold tracking-tight text-ink">
          <span className="h-4 w-1 rounded-chip bg-brand" aria-hidden="true" />
          {title}
          {recentFallback && (
            <span className="rounded-chip bg-surface-muted px-2 py-0.5 text-[11px] font-semibold text-muted">
              최근 등록순
            </span>
          )}
        </h2>
        <Link href={moreHref} className="flex shrink-0 items-center gap-0.5 text-xs font-semibold text-muted hover:text-brand">
          {moreLabel} <ChevronRight size={14} aria-hidden="true" />
        </Link>
      </div>

      {failed ? (
        <div className="flex min-h-24 items-center justify-between gap-2 rounded-card border border-line-light bg-surface px-4 text-sm text-ink shadow-sm">
          <p role="alert">축제를 불러오지 못했어요.</p>
          <button
            type="button"
            className="shrink-0 rounded-chip bg-brand px-3 py-1.5 text-xs font-bold text-surface"
            onClick={() => {
              setFailed(false);
              setAttempt((value) => value + 1);
            }}
          >
            다시 시도
          </button>
        </div>
      ) : !items ? (
        <div role="status" className="flex min-h-36 items-center justify-center rounded-card border border-line-light bg-surface-muted/50 text-sm text-muted">
          축제를 불러오는 중이에요.
        </div>
      ) : items.length === 0 ? (
        <div className="flex min-h-24 items-center justify-center rounded-card border border-line-light bg-surface-muted/50 px-4 text-sm text-muted">
          {personalized ? "선택한 취향에 맞는 축제를 준비 중이에요." : recent ? "최근 등록된 축제가 없어요." : "진행 중인 축제가 없어요."}
        </div>
      ) : (
        <FestivalCarousel items={items} ariaLabel={title} />
      )}
    </section>
  );
}
