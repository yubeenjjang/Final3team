import { afterEach, describe, expect, it, vi } from "vitest";
import { listFestivals, type FestivalListItem } from "./api";
import { festivalPickerState, listPickerFestivals, sortPickerFestivals } from "./festivalPickerOrder";

vi.mock("./api", () => ({ listFestivals: vi.fn() }));
const list = vi.mocked(listFestivals);
function item(id: string, start: string | null, end: string | null): FestivalListItem {
  return { festival_id: id, name: id, start_date: start, end_date: end } as FestivalListItem;
}
afterEach(() => list.mockReset());

describe("shared festival picker ordering", () => {
  it("places ongoing limited events before upcoming events, long events and unknown schedules", () => {
    const source = [
      item("long", "2026-01-01", "2026-12-31"),
      item("later", "2027-01-05", "2027-01-08"),
      item("unknown", null, null),
      item("current", "2026-12-20", "2026-12-31"),
      item("soon", "2026-12-30", "2027-01-01"),
    ];
    expect(sortPickerFestivals(source, "2026-12-28").map(x => x.festival_id))
      .toEqual(["current", "soon", "later", "long", "unknown"]);
    expect(source[0].festival_id).toBe("long");
  });

  it("uses inclusive 180-day duration and never labels an ended long event as active", () => {
    expect(festivalPickerState(item("long", "2026-01-01", "2026-06-29"), "2026-03-01").label).toBe("장기 행사");
    expect(festivalPickerState(item("limited", "2026-01-01", "2026-06-28"), "2026-03-01").label).toBe("진행 중");
    expect(festivalPickerState(item("ended", "2026-01-01", "2026-12-27"), "2026-12-28").label).toBe("종료");
    expect(festivalPickerState(item("last-day", "2026-12-20", "2026-12-28"), "2026-12-28").label).toBe("진행 중");
  });

  it("loads later pages before sorting so early backend pages cannot hide upcoming events", async () => {
    const long = Array.from({ length: 100 }, (_, n) => item(String(n), "2026-01-01", "2026-12-31"));
    list.mockResolvedValueOnce({ items: long, total: 101 } as Awaited<ReturnType<typeof listFestivals>>)
      .mockResolvedValueOnce({ items: [item("later-page", "2026-12-28", "2026-12-31")], total: 101 } as Awaited<ReturnType<typeof listFestivals>>);
    const result = await listPickerFestivals();
    expect(result).toHaveLength(101);
    expect(list.mock.calls[1][0]).toMatchObject({ page: 2, sort: "start_date", status: "ongoing,upcoming" });
  });
});
