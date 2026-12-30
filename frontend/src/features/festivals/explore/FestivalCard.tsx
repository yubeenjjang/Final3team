"use client";

import Image from "next/image";
import Link from "next/link";
import { useState } from "react";
import { CalendarDays, MapPin } from "lucide-react";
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

        </div>
        <div className="space-y-1 py-2 pl-2.5 pr-12 text-ink">
          <h2 className="truncate text-xs font-black leading-tight">{item.name}</h2>
          {badge ? (
            <span className="inline-flex rounded-chip bg-brand-soft px-2 py-0.5 text-[10px] font-extrabold text-ink">
              {badge}
            </span>
          ) : null}
          <div className="flex items-center gap-1 text-[9px] font-semibold">
            <CalendarDays className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{period}</span>
          </div>
          <div className="flex items-center gap-1 text-[9px] font-semibold text-muted">
            <MapPin className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{locationText}</span>
          </div>
          {imageSrc && item.image_credit?.trim() ? (
            <p className="break-words text-[10px] text-muted">사진 출처: {item.image_credit.trim()}</p>
          ) : null}
        </div>
      </Link>
      <FavoriteButton
        festivalId={item.festival_id}
        appearance="icon"
        className="absolute bottom-0 right-0 z-10 [&_svg]:stroke-ink"
      />
    </div>
  );
}
