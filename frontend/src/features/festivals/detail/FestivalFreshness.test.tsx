import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FestivalFreshness, FESTIVAL_STALE_AFTER_MS } from "./FestivalFreshness";

const NOW = Date.parse("2026-12-29T03:00:00Z");
beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("festival last information update", () => {
  it("shows the source timestamp in Korean time without a delay warning for recent data", () => {
    render(<FestivalFreshness lastSyncedAt="2026-12-29T01:30:00Z" />);
    expect(screen.getByText("2026.12.29 10:30 (한국 시간)")).toHaveAttribute("dateTime", "2026-12-29T01:30:00.000Z");
    expect(screen.queryByText(/정보 갱신이 지연/)).not.toBeInTheDocument();
  });

  it.each([-1, 0, 1])("warns at the 48-hour boundary, offset %i ms", offset => {
    render(<FestivalFreshness lastSyncedAt={new Date(NOW - FESTIVAL_STALE_AFTER_MS - offset).toISOString()} />);
    expect(Boolean(screen.queryByText(/정보 갱신이 지연/))).toBe(offset >= 0);
  });

  it.each([null, undefined, "", "not-a-date", "2026-12-30T03:00:00Z"])("handles a missing, invalid or future timestamp: %s", value => {
    render(<FestivalFreshness lastSyncedAt={value} />);
    expect(screen.getByText("갱신 시각을 확인할 수 없어요.")).toBeInTheDocument();
    expect(screen.queryByText(/정보 갱신이 지연/)).not.toBeInTheDocument();
    expect(screen.getByText(/방문 전 축제의 최신 공식 안내/)).toBeInTheDocument();
  });

  it("updates while the page stays open and clears the warning when fresh data arrives", () => {
    const timestamp = new Date(NOW - FESTIVAL_STALE_AFTER_MS + 30_000).toISOString();
    const view = render(<FestivalFreshness lastSyncedAt={timestamp} />);
    expect(screen.queryByText(/정보 갱신이 지연/)).not.toBeInTheDocument();
    act(() => vi.advanceTimersByTime(60_000));
    expect(screen.getByText(/정보 갱신이 지연/)).toBeInTheDocument();
    view.rerender(<FestivalFreshness lastSyncedAt={new Date(Date.now()).toISOString()} />);
    expect(screen.queryByText(/정보 갱신이 지연/)).not.toBeInTheDocument();
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
