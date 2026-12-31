"use client";

import { Heart } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";
import { getAuthSessionVersion, getAuthUser, getAuthUserServerSnapshot, subscribeAuth } from "@/lib/api/auth";
import {
  ensureFavoritesLoaded,
  getFavoritesVersion,
  isFestivalFavorite,
  setFestivalFavorite,
  subscribeFavorites,
} from "./favoriteStore";

export function FavoriteButton({
  festivalId,
  appearance = "button",
  className = "",
}: {
  festivalId: string;
  appearance?: "button" | "icon";
  className?: string;
}) {
  const user = useSyncExternalStore(subscribeAuth, getAuthUser, getAuthUserServerSnapshot);
  useSyncExternalStore(subscribeFavorites, getFavoritesVersion, () => 0);
  const sessionVersion = useSyncExternalStore(subscribeAuth, getAuthSessionVersion, () => 0);
  const userId = user?.userId;
  const favorite = userId ? isFestivalFavorite(userId, festivalId) : false;
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (userId) void ensureFavoritesLoaded(userId);
  }, [sessionVersion, userId]);

  async function toggle() {
    if (!user) {
      window.open(`/auth/login?next=${encodeURIComponent(window.location.pathname)}`, "_self");
      return;
    }
    if (busy) return;
    setBusy(true);
    try {
      await setFestivalFavorite(user.userId, festivalId, !favorite);
    } catch {
      // The shared store restores the previous value on request failure.
    } finally {
      setBusy(false);
    }
  }

  return (
    <button
      type="button"
      aria-label={favorite ? "찜 해제" : "찜하기"}
      aria-pressed={favorite}
      disabled={busy}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        void toggle();
      }}
      className={`grid h-11 w-11 place-items-center text-surface transition-transform active:scale-95 disabled:opacity-60 ${
        appearance === "icon"
          ? "bg-transparent"
          : "rounded-chip border border-surface/80 bg-ink/45 shadow-md backdrop-blur-sm"
      } ${className}`}
    >
      <Heart
        className={`${appearance === "icon" ? "h-6 w-6 drop-shadow-[0_1px_2px_rgba(0,0,0,0.75)]" : "h-5 w-5"} ${
          favorite
            ? "fill-brand text-brand drop-shadow-[0_1px_3px_rgba(255,75,134,0.65)]"
            : "fill-transparent text-surface"
        }`}
        aria-hidden="true"
      />
    </button>
  );
}
