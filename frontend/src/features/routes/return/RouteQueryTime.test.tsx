import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RouteQueryTime } from "./RouteQueryTime";

beforeEach(() => window.sessionStorage.clear());
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it.each([undefined, null, "", "not-a-date", "2026-12-29T01:20:00"])(
  "does not invent a query time for missing or invalid API timestamp %s", (queriedAt) => {
    // An old local request timestamp must not replace the provider query timestamp.
    window.sessionStorage.setItem("noldaga.route-query-time.rr_old", "2026-12-29T01:20:00.000Z");
    render(<RouteQueryTime queriedAt={queriedAt} />);
    expect(screen.getByRole("region", { name: "경로 조회 시각" })).toHaveTextContent("확인 불가");
    expect(document.querySelector("time")).toBeNull();
  },
);

it.each(["2026-12-29T01:20:00.000Z", "2026-12-29T10:20:00+09:00"])(
  "displays the API query timestamp in Korean time without browser history: %s", (queriedAt) => {
    render(<RouteQueryTime queriedAt={queriedAt} />);
    expect(screen.getByText(/10:20:00/)).toHaveAttribute("datetime", queriedAt);
    expect(screen.getByText(/경로 제공업체에서/)).toBeInTheDocument();
  },
);

it("updates the displayed API timestamp when the result changes", () => {
  const view = render(<RouteQueryTime queriedAt="2026-12-29T01:20:00.000Z" />);
  view.rerender(<RouteQueryTime queriedAt="2026-12-29T02:30:00.000Z" />);
  expect(screen.getByText(/11:30:00/)).toHaveAttribute("datetime", "2026-12-29T02:30:00.000Z");
});

it("shows the API timestamp when browser storage is blocked", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  render(<RouteQueryTime queriedAt="2026-12-29T01:20:00.000Z" />);
  expect(screen.getByText(/10:20:00/)).toBeInTheDocument();
});
