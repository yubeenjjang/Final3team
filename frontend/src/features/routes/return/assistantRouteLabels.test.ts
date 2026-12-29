import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { clearAssistantRouteLabels, readAssistantRouteLabels, rememberAssistantRouteLabels, withAssistantRouteLabels } from "./assistantRouteLabels";
import type { ReadyRoute } from "./api";
const labels = { routeId: "rr_fixture01", originName: "청계천의 빛", destinationName: "강남역" };
const route = { route_request_id: labels.routeId, origin: { lat: 37, lng: 127 }, destination: { lat: 38, lng: 128 }, route_candidates: [] } as unknown as ReadyRoute;
beforeEach(() => { vi.useFakeTimers(); clearAssistantRouteLabels(); window.sessionStorage.clear(); });
afterEach(() => { clearAssistantRouteLabels(); vi.useRealTimers(); });
it("hands labels only to the matching route and never persists them", () => {
  rememberAssistantRouteLabels(labels);
  expect(readAssistantRouteLabels(labels.routeId)).toEqual(labels);
  expect(readAssistantRouteLabels("rr_other")).toBeUndefined();
  expect(window.sessionStorage.length).toBe(0);
  expect(window.location.href).not.toContain(encodeURIComponent(labels.destinationName));
});
it("expires labels after one minute", () => {
  rememberAssistantRouteLabels(labels); vi.advanceTimersByTime(60_000);
  expect(readAssistantRouteLabels(labels.routeId)).toBeUndefined();
});
it("clears labels on page exit", () => {
  rememberAssistantRouteLabels(labels); window.dispatchEvent(new Event("pagehide"));
  expect(readAssistantRouteLabels(labels.routeId)).toBeUndefined();
});
it("fills missing display names without changing endpoints or the original response", () => {
  const result = withAssistantRouteLabels(route, labels);
  expect(result.origin).toEqual({ lat: 37, lng: 127, name: labels.originName });
  expect(result.destination.name).toBe(labels.destinationName);
  expect(result.route_candidates).toBe(route.route_candidates);
  expect(route.origin.name).toBeUndefined();
});
it("prioritizes each server name or label over the supplied display text", () => {
  const result = withAssistantRouteLabels({ ...route, origin: { name: "서버 출발", label: "서버 보조" }, destination: { label: "서버 도착" } }, labels);
  expect(result.origin.name).toBe("서버 출발"); expect(result.destination.label).toBe("서버 도착");
  expect(result.destination.name).toBeUndefined();
});
it("fills only the missing endpoint", () => {
  const result = withAssistantRouteLabels({ ...route, origin: { name: "서버 출발" }, destination: { name: "  ", label: "" } }, labels);
  expect(result.origin.name).toBe("서버 출발"); expect(result.destination.name).toBe(labels.destinationName);
});
it("never applies labels from another route", () => {
  expect(withAssistantRouteLabels(route, { ...labels, routeId: "rr_other" })).toBe(route);
});
it("does not invent missing fallback information", () => {
  expect(withAssistantRouteLabels(route)).toBe(route);
  expect(withAssistantRouteLabels(route, { routeId: labels.routeId }).origin.name).toBeUndefined();
});
