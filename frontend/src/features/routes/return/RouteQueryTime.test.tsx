import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RouteQueryTime } from "./RouteQueryTime";
import { readRouteQueryTime, rememberRouteQueryTime } from "./routeQueryTime";

beforeEach(() => window.sessionStorage.clear());
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("does not invent a current time for an old result without a recorded request", () => {
  render(<RouteQueryTime routeId="rr_old" />);
  expect(screen.getByRole("region", { name: "경로 조회 시각" })).toHaveTextContent("확인 불가");
  expect(screen.getByText(/조회 시각 기록이 없는/)).toBeInTheDocument();
  expect(document.querySelector("time")).toBeNull();
});

it("preserves each route's first request timestamp and displays it in Korean time", () => {
  rememberRouteQueryTime("rr_first", "2026-12-29T01:20:00.000Z");
  rememberRouteQueryTime("rr_first", "2026-12-29T02:30:00.000Z");
  rememberRouteQueryTime("rr_second", "2026-12-29T03:00:00.000Z");
  expect(readRouteQueryTime("rr_first")).toBe("2026-12-29T01:20:00.000Z");
  expect(readRouteQueryTime("rr_second")).toBe("2026-12-29T03:00:00.000Z");
  render(<RouteQueryTime routeId="rr_first" />);
  expect(screen.getByText(/10:20:00/)).toHaveAttribute("datetime", "2026-12-29T01:20:00.000Z");
});

it("treats malformed stored timestamps as unknown", () => {
  window.sessionStorage.setItem("noldaga.route-query-time.rr_invalid", "not-a-date");
  rememberRouteQueryTime("rr_invalid_input", "invalid");
  expect(readRouteQueryTime("rr_invalid_input")).toBeUndefined();
  render(<RouteQueryTime routeId="rr_invalid" />);
  expect(screen.getByRole("region", { name: "경로 조회 시각" })).toHaveTextContent("확인 불가");
});

it("keeps the result usable if browser storage is blocked", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  expect(() => rememberRouteQueryTime("rr_blocked", "2026-12-29T01:20:00.000Z")).not.toThrow();
  render(<RouteQueryTime routeId="rr_blocked" />);
  expect(screen.getByRole("region", { name: "경로 조회 시각" })).toHaveTextContent("확인 불가");
});
