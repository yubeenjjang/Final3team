import { listFestivals, type FestivalListItem, type ListFestivalsQuery } from "./api";
import { getSeoulDate } from "../live-info/liveInfoUtils";

type FestivalDates = Pick<FestivalListItem, "start_date" | "end_date" | "event_status">;
const DAY = 86_400_000;
// The catalog has no permanent-event flag. Only a known duration is classified.
export function festivalPickerState(festival: FestivalDates, today = getSeoulDate(new Date())) {
  const { start_date: start, end_date: end } = festival;
  if (end && end < today) return { rank: 4, label: "종료" };
  if (start && end && Date.parse(end) - Date.parse(start) >= 179 * DAY) {
    return { rank: 2, label: "장기 행사" };
  }
  if (start && start > today) return { rank: 1, label: "개최 예정" };
  if (start && end && start <= today && today <= end) return { rank: 0, label: "진행 중" };
  return { rank: 3, label: "일정 확인" };
}

export function sortPickerFestivals(items: FestivalListItem[], today = getSeoulDate(new Date())) {
  return [...items].sort((a, b) =>
    festivalPickerState(a, today).rank - festivalPickerState(b, today).rank
    || (a.start_date ?? "9999").localeCompare(b.start_date ?? "9999")
    || a.name.localeCompare(b.name, "ko")
    || a.festival_id.localeCompare(b.festival_id));
}

export async function listPickerFestivals(
  query: Pick<ListFestivalsQuery, "q"> = {},
  signal?: AbortSignal,
  includeEnded = false,
) {
  const items: FestivalListItem[] = [];
  const seen = new Set<string>();
  for (let page = 1; ; page++) {
    const result = await listFestivals({
      ...query, status: (includeEnded ? "ongoing,upcoming,ended" : "ongoing,upcoming") as ListFestivalsQuery["status"],
      sort: "start_date", page, page_size: 100,
    }, signal);
    let added = 0;
    for (const item of result.items) {
      if (!seen.has(item.festival_id)) {
        seen.add(item.festival_id);
        items.push(item);
        added++;
      }
    }
    if (!added || !result.total || items.length >= result.total || result.items.length < 100) break;
  }
  return sortPickerFestivals(items);
}
