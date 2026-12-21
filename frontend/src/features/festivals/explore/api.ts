import { apiGet } from "@/lib/api/client";
import type { components, operations } from "@/lib/api/schema";
import { listMockFestivals } from "./mockFestivals";

export type FestivalListItem = components["schemas"]["FestivalListItem"];
export type FestivalPage = components["schemas"]["FestivalPage"];
export type RecommendedFestivalItem = FestivalListItem & {
  score: number | null;
  applied_tags: string[];
  recommendation_reason: string[];
};
export type RecommendedFestivalPage = {
  items: RecommendedFestivalItem[];
  score_version: string;
  total: number;
  page: number;
  page_size: number;
  fallback: "all_festivals" | null;
};
export type RecentFestivalPage = Pick<FestivalPage, "total" | "page" | "page_size"> & {
  items: (FestivalListItem & { published_at: string })[];
  is_mock: boolean;
};
export type PopularFestivalItem = FestivalListItem & {
  views_7d: number;
  favorites_7d: number;
};
export type PopularFestivalPage = {
  items: PopularFestivalItem[];
  window: "7d";
  total: number;
  page: number;
  page_size: number;
  fallback: "recent" | null;
};
export type ListFestivalsQuery = NonNullable<
  operations["list_festivals_api_v1_festivals_get"]["parameters"]["query"]
>;

/** 기본 목록: 진행 중 + 예정 */
export const DEFAULT_STATUSES = "ongoing,upcoming";

/**
 * Fetch paginated festival list from A02.
 */
export function listFestivals(
  query: ListFestivalsQuery,
  signal?: AbortSignal,
): Promise<FestivalPage> {
  if (
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_USE_MOCK_FESTIVALS === "1"
  ) {
    return Promise.resolve(listMockFestivals(query));
  }

  return apiGet<FestivalPage>("/festivals", {
    query: {
      region: query.region,
      q: query.q ?? undefined,
      // 상태를 고르지 않으면 끝난 축제는 빼고 진행 중·예정만 (A02 여러 상태 필터 I13)
      status: (query.status ?? DEFAULT_STATUSES) as ListFestivalsQuery["status"],
      sort: query.sort,
      page: query.page,
      page_size: query.page_size,
    },
    signal,
  });
}

/** 저장된 5유형 취향과 축제 판정 결과를 조합한 A38 맞춤 추천 목록. */
export function listRecommendedFestivals(
  query: {
    region?: ListFestivalsQuery["region"];
    date_from?: string;
    date_to?: string;
    page: number;
    page_size: number;
  },
  signal?: AbortSignal,
): Promise<RecommendedFestivalPage> {
  return apiGet<RecommendedFestivalPage>("/festivals/recommended", {
    query,
    signal,
  });
}

/** 최근 7일 조회·관심 지표 기반 A39 인기 축제 목록 (지표 부족 시 recent fallback). */
export function listPopularFestivals(
  query: {
    region?: ListFestivalsQuery["region"];
    page: number;
    page_size: number;
  },
  signal?: AbortSignal,
): Promise<PopularFestivalPage> {
  return apiGet<PopularFestivalPage>("/festivals/popular", {
    query,
    signal,
  });
}

/** 최근에 공개된 축제 목록 (A41). */
export function listRecentFestivals(
  query: { region?: ListFestivalsQuery["region"]; page: number; page_size: number },
  signal?: AbortSignal,
): Promise<RecentFestivalPage> {
  return apiGet<RecentFestivalPage>("/festivals/recent", { query, signal });
}
