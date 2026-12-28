"use client";

import Image from "next/image";
import Link from "next/link";
import { useState } from "react";
import { CalendarDays, MapPin } from "lucide-react";
import { FestivalImageCredit } from "@/components/FestivalImageCredit";
import { FestivalImagePlaceholder } from "@/components/FestivalImagePlaceholder";
import { FavoriteButton } from "@/features/favorites/FavoriteButton";
import type { FestivalListItem } from "./api";
import { dday, formatFestivalPeriod } from "./dday";
import { getRegionLabel } from "./regions";

export interface FestivalCardProps {
  item: FestivalListItem;
  today?: string;
  className?: string;
}

export function FestivalCard({
  item,
  today,
  className = "",
}: FestivalCardProps) {
  const [failedSrcs, setFailedSrcs] = useState<string[]>([]);
  const badge =
    item.event_status === "cancelled"
      ? "취소"
      : dday(item.start_date, item.end_date, today);
  const period = formatFestivalPeriod(item.start_date, item.end_date);
  const regionLabel = getRegionLabel(item.region_code);
  const locationText = item.venue_name
    ? `${regionLabel} · ${item.venue_name}`
    : regionLabel;
  const imageSrc = [item.image_url, item.thumbnail_url].find(
    (src) => src && !failedSrcs.includes(src),
  );

  return (
    <div className={`relative min-w-0 ${className}`}>
      <Link
        href={`/festivals/${item.festival_id}`}
        data-testid={`festival-card-${item.festival_id}`}
        className="group block w-full min-w-0 overflow-hidden rounded-card-lg bg-surface shadow-card transition-shadow hover:shadow-md"
      >
        <div className="relative aspect-square w-full overflow-hidden bg-surface-soft/45">
          {imageSrc ? (
            <Image
              key={imageSrc}
              src={imageSrc}
              alt={item.name}
              fill
              sizes="(max-width: 767px) 40vw, 180px"
              unoptimized
              onError={() => setFailedSrcs((sources) => [...sources, imageSrc])}
              className="festival-card-image bg-ink/5"
            />
          ) : (
            <FestivalImagePlaceholder />
          )}

          {badge ? (
            <span className="absolute left-2 top-2 rounded-chip bg-brand px-2.5 py-1 text-[11px] font-extrabold text-surface shadow-sm">
              {badge}
            </span>
          ) : null}
          <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-ink/70 via-ink/25 to-transparent px-2.5 pb-2 pt-5 text-surface">
            <h2 className="truncate text-[12px] font-black leading-tight">{item.name}</h2>
          </div>
        </div>
        {imageSrc && <FestivalImageCredit credit={item.image_credit} />}
        <div className="space-y-1 px-2.5 py-2 text-ink">
          <div className="flex items-center gap-1 text-[9px] font-semibold">
            <CalendarDays className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{period}</span>
          </div>
          <div className="flex items-center gap-1 text-[9px] font-semibold text-muted">
            <MapPin className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{locationText}</span>
          </div>
        </div>
      </Link>
      <FavoriteButton
        festivalId={item.festival_id}
        appearance="icon"
        className="absolute right-0 top-0 z-10"
      />
    </div>
  );
}
