"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { FavoriteButton } from "@/features/favorites/FavoriteButton";

import { formatFestivalPeriod } from "../../explore/dday";
import { listFestivals, listRecommendedFestivals, type FestivalListItem } from "../../explore/api";

const SHOWN = 3;

/** 맞춤 추천(A38)에서 고르고, 취향을 정하지 않았으면 곧 열릴 축제를 보여 준다. */
async function loadNext(festivalId: string, signal: AbortSignal): Promise<FestivalListItem[]> {
  const others = (items: FestivalListItem[]) => items.filter((item) => item.festival_id !== festivalId).slice(0, SHOWN);
  const recommended = others((await listRecommendedFestivals({ page: 1, page_size: SHOWN + 1 }, signal)).items);
  if (recommended.length > 0) return recommended;
  return others((await listFestivals({ status: "upcoming", page: 1, page_size: SHOWN + 1 }, signal)).items);
}

export function NextFestivals({ festivalId }: { festivalId: string }) {
  const [items, setItems] = useState<FestivalListItem[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    loadNext(festivalId, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setItems(next);
      })
      // 덤으로 보여 주는 목록이라 실패하면 카드만 남긴다.
      .catch(() => undefined);
    return () => controller.abort();
  }, [festivalId]);

  if (items.length === 0) return null;
  return (
    <section aria-labelledby="next-festivals-title">
      <h2 id="next-festivals-title" className="text-lg font-black">다음엔 여기 어때요?</h2>
      <ul className="divide-y divide-line-light">
        {items.map((item) => (
          <li key={item.festival_id} className="flex items-center justify-between gap-3 py-2">
            <Link href={`/festivals/${encodeURIComponent(item.festival_id)}`} className="min-w-0 flex-1">
              <span className="block truncate text-sm font-extrabold">{item.name}</span>
              <span className="block text-xs text-muted">{formatFestivalPeriod(item.start_date, item.end_date)}</span>
            </Link>
            <FavoriteButton festivalId={item.festival_id} />
          </li>
        ))}
      </ul>
    </section>
  );
}
