"use client";

import Image from "next/image";
import Link from "next/link";
import { Heart, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { RequireAuth } from "@/components/RequireAuth";
import { FestivalImagePlaceholder } from "@/components/FestivalImagePlaceholder";
import { FestivalCard } from "@/features/festivals/explore/FestivalCard";
import { formatFestivalPeriod } from "@/features/festivals/explore/dday";
import { getRegionLabel } from "@/features/festivals/explore/regions";
import type { FestivalListItem } from "@/features/festivals/explore/api";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import { FavoriteButton } from "./FavoriteButton";
import { listFavorites, type FavoriteItem } from "./api";

type FavoriteFestival = FavoriteItem & { detail: FestivalListItem | null };

export function FavoriteFestivalListView() {
  const [items, setItems] = useState<FavoriteFestival[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    listFavorites(controller.signal)
      .then(async (result) => {
        const loaded: FavoriteFestival[] = [];
        // 찜 목록에는 이름·썸네일만 있어 날짜·장소는 상세에서 보완한다.
        // 한 번에 요청하는 수를 제한해 찜이 많아도 API에 부하를 몰지 않는다.
        for (let offset = 0; offset < result.items.length; offset += 6) {
          if (controller.signal.aborted) return;
          const batch = await Promise.all(result.items.slice(offset, offset + 6).map(async (item) => {
            try {
              const detail = await getFestivalDetail(item.festival_id, controller.signal);
              return { ...item, detail };
            } catch {
              return { ...item, detail: null };
            }
          }));
          loaded.push(...batch);
        }
        if (!controller.signal.aborted) setItems(loaded);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [attempt]);

  return (
    <RequireAuth nextPath="/festivals/favorites">
      <div className="space-y-6 px-4 py-5 md:px-8 md:py-8">
        <header>
          <h1 className="flex items-center gap-2 text-[28px] font-black text-ink">
            <Heart className="h-7 w-7 fill-brand text-brand" aria-hidden="true" />
            찜한 축제·행사
          </h1>
          <p className="mt-2 text-sm text-muted">내가 찜한 축제·행사를 한눈에 확인해 보세요.</p>
        </header>

        {failed ? (
          <button
            type="button"
            onClick={() => {
              setFailed(false);
              setItems(null);
              setAttempt((value) => value + 1);
            }}
            className="flex w-full items-center justify-center gap-2 rounded-card-lg border border-line-light py-8 text-sm font-bold text-ink"
          >
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
            다시 불러오기
          </button>
        ) : !items ? (
          <div className="h-48 animate-pulse rounded-card-lg bg-surface-muted" />
        ) : items.length === 0 ? (
          <div className="rounded-card-lg bg-surface-soft px-4 py-16 text-center text-sm text-muted">
            아직 찜한 축제·행사가 없어요.
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-x-2 gap-y-4 md:grid-cols-3 md:gap-5 lg:grid-cols-4">
            {items.map((item) => item.detail ? (
              <FestivalCard key={item.festival_id} item={item.detail} />
            ) : (
              <div key={item.festival_id} className="relative min-w-0">
                <Link
                  href={`/festivals/${item.festival_id}`}
                  className="block w-full min-w-0 overflow-hidden rounded-card-lg bg-surface shadow-card transition-shadow hover:shadow-md"
                >
                  <div className="relative aspect-square overflow-hidden bg-surface-soft">
                    {item.thumbnail_url ? (
                      <Image
                        src={item.thumbnail_url}
                        alt={item.name}
                        fill
                        unoptimized
                        className="festival-card-image"
                      />
                    ) : (
                      <FestivalImagePlaceholder />
                    )}
                    <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-ink/70 via-ink/25 to-transparent px-2.5 pb-2 pt-5 text-surface">
                      <h2 className="truncate text-[12px] font-black leading-tight">{item.name}</h2>
                    </div>
                  </div>
                  <div className="space-y-1 px-2.5 py-2 text-xs text-muted">
                    {item.start_date || item.end_date ? (
                      <p>{formatFestivalPeriod(item.start_date ?? null, item.end_date ?? null)}</p>
                    ) : null}
                    {item.region_code ? <p>{getRegionLabel(item.region_code)}</p> : null}
                    <p>상세 정보를 불러오지 못했어요. 상세 화면에서 확인해 주세요.</p>
                  </div>
                  {(item.image_url || item.thumbnail_url) && item.image_credit?.trim() ? (
                    <p className="px-2.5 pb-2 text-[10px] leading-snug text-muted">사진 출처: {item.image_credit.trim()}</p>
                  ) : null}
                </Link>
                <FavoriteButton festivalId={item.festival_id} appearance="icon" className="absolute right-0 top-0 z-10" />
              </div>
            ))}
          </div>
        )}
      </div>
    </RequireAuth>
  );
}
