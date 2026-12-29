const PREFIX = "noldaga.route-query-time.";

function validTimestamp(value: string | null): value is string {
  return Boolean(value && /^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(value)
    && Number.isFinite(Date.parse(value)));
}

export function readRouteQueryTime(routeId: string): string | undefined {
  if (typeof window === "undefined" || !routeId) return;
  try {
    const value = window.sessionStorage.getItem(`${PREFIX}${routeId}`);
    return validTimestamp(value) ? value : undefined;
  } catch { return; }
}

/** Browser request time only; never replace it with the time a saved result is opened. */
export function rememberRouteQueryTime(routeId: string, requestedAt: string): void {
  if (typeof window === "undefined" || !routeId || !validTimestamp(requestedAt)) return;
  try {
    if (!readRouteQueryTime(routeId)) window.sessionStorage.setItem(`${PREFIX}${routeId}`, requestedAt);
  } catch { /* Storage is optional; an unknown time is safer than a fabricated current time. */ }
}
