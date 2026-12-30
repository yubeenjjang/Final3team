import { getAuthSessionVersion, getAuthUser } from "@/lib/api/auth";
import { listFavorites, removeFavorite, saveFavorite } from "./api";

let ids = new Set<string>();
let owner: { userId: string; sessionVersion: number; loaded: boolean } | null = null;
let pendingLoad: Promise<void> | null = null;
let version = 0;
const listeners = new Set<() => void>();

function emit() {
  version += 1;
  for (const listener of listeners) listener();
}

export function subscribeFavorites(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getFavoritesVersion() {
  return version;
}

function isCurrent(account: NonNullable<typeof owner>) {
  return owner === account && getAuthSessionVersion() === account.sessionVersion
    && getAuthUser()?.userId === account.userId;
}

export function isFestivalFavorite(userId: string, festivalId: string) {
  return owner !== null && owner.userId === userId && isCurrent(owner) && ids.has(festivalId);
}

export function ensureFavoritesLoaded(userId: string) {
  if (getAuthUser()?.userId !== userId) return;
  if (!owner || !isCurrent(owner)) {
    owner = { userId, sessionVersion: getAuthSessionVersion(), loaded: false };
    ids = new Set();
    pendingLoad = null;
    emit();
  }

  const account = owner;
  if (account.loaded) return;
  if (pendingLoad) return pendingLoad;
  pendingLoad = listFavorites()
    .then((page) => {
      if (!isCurrent(account)) return;
      ids = new Set(page.items.map((item) => item.festival_id));
      account.loaded = true;
      emit();
    })
    .catch(() => undefined)
    .finally(() => {
      if (owner === account) pendingLoad = null;
    });
  return pendingLoad;
}

export async function setFestivalFavorite(userId: string, festivalId: string, favorite: boolean) {
  const loading = ensureFavoritesLoaded(userId);
  const account = owner;
  if (loading) await loading;
  if (!account || account.userId !== userId || !isCurrent(account)) return;

  const previous = ids.has(festivalId);
  if (favorite) ids.add(festivalId);
  else ids.delete(festivalId);
  emit();
  try {
    if (favorite) await saveFavorite(festivalId);
    else await removeFavorite(festivalId);
  } catch (error) {
    if (isCurrent(account)) {
      if (previous) ids.add(festivalId);
      else ids.delete(festivalId);
      emit();
    }
    throw error;
  }
}
