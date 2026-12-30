import type { ReadyRoute } from "./api";

export type AssistantRouteLabels = { routeId: string; originName?: string; destinationName?: string };
let pending: (AssistantRouteLabels & { expiresAt: number }) | undefined;
let timer: number | undefined;
export function clearAssistantRouteLabels() {
  pending = undefined;
  window.clearTimeout(timer);
  window.removeEventListener("pagehide", clearAssistantRouteLabels);
}
export function rememberAssistantRouteLabels(labels: AssistantRouteLabels) {
  clearAssistantRouteLabels();
  pending = { ...labels, expiresAt: Date.now() + 60_000 };
  timer = window.setTimeout(clearAssistantRouteLabels, 60_000);
  window.addEventListener("pagehide", clearAssistantRouteLabels);
}
export function readAssistantRouteLabels(routeId: string): AssistantRouteLabels | undefined {
  if (pending?.routeId !== routeId || Date.now() >= pending.expiresAt) return;
  return { routeId, originName: pending.originName, destinationName: pending.destinationName };
}
/** Display-only fallback; never alter coordinates, candidates, stored responses or requests. */
export function withAssistantRouteLabels(route: ReadyRoute, labels?: AssistantRouteLabels): ReadyRoute {
  if (labels?.routeId !== route.route_request_id) return route;
  const hasName = (endpoint: ReadyRoute["origin"]) => Boolean(endpoint.name?.trim() || endpoint.label?.trim());
  return { ...route,
    origin: !hasName(route.origin) && labels.originName?.trim()
      ? { ...route.origin, name: labels.originName.trim() } : route.origin,
    destination: !hasName(route.destination) && labels.destinationName?.trim()
      ? { ...route.destination, name: labels.destinationName.trim() } : route.destination,
  };
}
