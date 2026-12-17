import type { ReadyRoute } from "./api";

// Keep the already rendered, normalized view in this tab only for a single Back.
type View = { route: ReadyRoute; candidate: string; fromLink: boolean };
let pending: (View & { url: string; until: number; entry: string; access: string }) | undefined;
let timer: number | undefined;
function clear() {
  pending = undefined;
  window.clearTimeout(timer);

  window.removeEventListener("pagehide", clear);
}
function entryKey() {
  return (window as Window & {navigation?: {currentEntry?: {key?: string}}}).navigation?.currentEntry?.key;
}

export function rememberBoardingView(view: View) {
  clear();
  const entry = entryKey();
  const access = sessionStorage.getItem(`noldaga.return-route.${view.route.route_request_id}`);
  if (!entry || !access) return;
  pending = { ...view, url: location.href, until: Date.now() + 60000, entry, access };
  timer = window.setTimeout(clear, 60000);

  window.addEventListener("pagehide", clear);
}

export function takeBoardingView(): View | undefined {
  const item = pending;
  if (!item) return;
  clear();
  if (item.entry !== entryKey() || item.url !== location.href || item.until <= Date.now()) return;
  try {
    if (sessionStorage.getItem(`noldaga.return-route.${item.route.route_request_id}`) === item.access) return item;
  } catch { return; }
}
