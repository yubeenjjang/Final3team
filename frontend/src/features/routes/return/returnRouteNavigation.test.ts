import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { clearAssistantReturn, readAssistantReturn, rememberAssistantReturn } from "./returnRouteNavigation";

const request = { id: "request-fixture", festivalId: "festival-fixture", destination: "시험 목적지" };
beforeEach(() => { vi.useFakeTimers(); clearAssistantReturn(); window.sessionStorage.clear(); });
afterEach(() => { clearAssistantReturn(); vi.useRealTimers(); });

it("hands off a destination in memory only and limits access to the matching request and festival", () => {
  rememberAssistantReturn(request);
  expect(readAssistantReturn(request.id, request.festivalId)).toEqual(request);
  expect(readAssistantReturn("other", request.festivalId)).toBeUndefined();
  expect(readAssistantReturn(request.id, "other")).toBeUndefined();
  expect(JSON.stringify(window.sessionStorage)).not.toContain(request.destination);
  clearAssistantReturn(request.id);
  expect(readAssistantReturn(request.id, request.festivalId)).toBeUndefined();
});

it("expires the destination after a minute", () => {
  rememberAssistantReturn(request);
  vi.advanceTimersByTime(60_000);
  expect(readAssistantReturn(request.id, request.festivalId)).toBeUndefined();
});

it("clears the destination when the page is left", () => {
  rememberAssistantReturn(request);
  window.dispatchEvent(new Event("pagehide"));
  expect(readAssistantReturn(request.id, request.festivalId)).toBeUndefined();
});
