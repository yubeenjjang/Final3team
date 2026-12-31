"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type MouseEvent } from "react";
import Link from "next/link";
import { ChevronRight, RotateCcw, Search, X } from "lucide-react";
import Image from "next/image";
import { TabPageHero } from "@/components/TabPageHero";
import { getAuthUser } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/client";
import { listFestivals, listPopularFestivals, listRecentFestivals, listRecommendedFestivals, type FestivalListItem, type ListFestivalsQuery } from "./api";
import { FestivalCarousel } from "./FestivalCarousel";
import { FestivalCard } from "./FestivalCard";
import { PreferenceSetupCta } from "@/features/accounts/profile/PreferenceSetupCta";
import { useFestivalPreferenceStatus } from "@/features/accounts/profile/useFestivalPreferenceStatus";
import {
  FESTIVAL_SECTION_CONFIG,
  FESTIVAL_SECTION_ORDER,
} from "./sectionConfig";
import {
  REGION_OPTIONS,
  getRegionLabel,
  STATUS_OPTIONS,
  type RegionFilter,
  type StatusFilter,
} from "./regions";

const PAGE_SIZE = 20;
const DATE_FIELD_CLASS = "h-9 min-w-0 rounded-chip border border-line-light bg-surface px-2 text-xs font-semibold text-ink";

type DateRange = { date_from?: string; date_to?: string };
type ExploreFilters = { region: RegionFilter; status: StatusFilter; searchQuery: string };

const DEFAULT_FILTERS: ExploreFilters = { region: "ALL", status: "", searchQuery: "" };

function saveExploreFilters(filters: ExploreFilters, searchInput = filters.searchQuery) {
  // Keep the filters on this history entry so a fresh visit gets defaults.
  window.history.replaceState({ ...window.history.state, noldagaFestivalExplore: { ...filters, searchInput } }, "");
}

type FestivalListSnapshot = {
  key: string;
  path: string;
  userId?: string;
  region: RegionFilter;
  status: StatusFilter;
  dateRange: DateRange;
  searchInput: string;
  searchQuery: string;
  items: FestivalListItem[];
  page: number;
  total: number;
  popularFallback: "recent" | null;
  scrollY: number;
};

// Keep the last list in memory and associate it with its own browser history entry.
let lastList: FestivalListSnapshot | undefined;

export function FestivalExploreView({
  mode = "sections",
  listTitle = "전체 축제·행사",
  personalized = false,
  popular = false,
  recent = false,
}: {
  mode?: "sections" | "list";
  listTitle?: string;
  personalized?: boolean;
  popular?: boolean;
  recent?: boolean;
} = {}) {
  const [filters, setFilters] = useState<ExploreFilters | null>(null);
  const { region, status, searchQuery } = filters ?? DEFAULT_FILTERS;
  const [dateRange, setDateRange] = useState<DateRange>({});
  const [dateError, setDateError] = useState<string | null>(null);
  const [searchInput, setSearchInput] = useState("");
  const updateFilters = useCallback((next: ExploreFilters) => {
    saveExploreFilters(next);
    setFilters(next);
  }, []);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [suggestions, setSuggestions] = useState<{
    query: string;
    items: FestivalListItem[];
    failed: boolean;
  } | null>(null);
  const suggestionQuery = searchInput.trim().slice(0, 50);
  const suggestionsLoading = suggestions?.query !== suggestionQuery;

  useEffect(() => {
    if (!suggestionsOpen || !suggestionQuery) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      listFestivals({
        q: suggestionQuery,
        status: "ongoing,upcoming,ended" as ListFestivalsQuery["status"],
        page: 1,
        page_size: PAGE_SIZE,
      }, controller.signal)
        .then((result) => {
          if (!controller.signal.aborted) {
            setSuggestions({ query: suggestionQuery, items: result.items, failed: false });
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setSuggestions({ query: suggestionQuery, items: [], failed: true });
          }
        });
    }, 300);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [suggestionQuery, suggestionsOpen]);

  const [items, setItems] = useState<FestivalListItem[]>([]);
  const [popularItems, setPopularItems] = useState<FestivalListItem[]>([]);
  const [popularFallback, setPopularFallback] = useState<"recent" | null>(null);
  const [recentItems, setRecentItems] = useState<FestivalListItem[]>([]);
  const [personalItems, setPersonalItems] = useState<FestivalListItem[]>([]);
  const [personalLoadState, setPersonalLoadState] = useState<"loading" | "ready" | "error">("loading");
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const preferenceStatus = useFestivalPreferenceStatus();
  const hasPersonalRecommendations = preferenceStatus === "completed";

  const moreRequest = useRef<AbortController | null>(null);
  const restoredList = useRef<FestivalListSnapshot | null>(null);
  const restoreScroll = useRef<number | null>(null);

  useLayoutEffect(() => {
    const state = window.history.state;
    const saved = lastList;
    if (saved && saved.key === state?.festivalListKey
      && saved.path === window.location.pathname && saved.userId === getAuthUser()?.userId) {
      restoredList.current = saved;
      restoreScroll.current = saved.scrollY;
      setFilters({ region: saved.region, status: saved.status, searchQuery: saved.searchQuery });
      setDateRange(saved.dateRange);
      setSearchInput(saved.searchInput);
      setItems(saved.items);
      setPage(saved.page);
      setTotal(saved.total);
      setPopularFallback(saved.popularFallback);
      setLoading(false);
      return;
    }
    const savedFilters = state?.noldagaFestivalExplore as (ExploreFilters & { searchInput?: string }) | undefined;
    const initialFilters = savedFilters ?? DEFAULT_FILTERS;
    setFilters(initialFilters);
    setSearchInput(savedFilters?.searchInput ?? initialFilters.searchQuery);
  }, []);

  const filtersReady = filters !== null;
  useLayoutEffect(() => {
    if (!filtersReady || restoreScroll.current === null) return;
    const top = restoreScroll.current;
    const frame = window.requestAnimationFrame(() => {
      window.scrollTo({ top, behavior: "instant" });
      restoreScroll.current = null;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [filtersReady]);

  function rememberListForDetail(event: MouseEvent<HTMLDivElement>) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey
      || event.shiftKey || event.altKey || loading || !items.length) return;
    const link = event.target instanceof Element ? event.target.closest("a") : null;
    if (!link || link.target === "_blank" || link.origin !== window.location.origin
      || !/^\/festivals\/fst_[^/]+$/.test(link.pathname)) return;
    const key = window.crypto.randomUUID();
    try {
      window.history.replaceState({ ...window.history.state, festivalListKey: key }, "");
    } catch {
      return;
    }
    lastList = {
      key, path: window.location.pathname, userId: getAuthUser()?.userId,
      region, status, dateRange, searchInput, searchQuery, items, page, total,
      popularFallback, scrollY: window.scrollY,
    };
  }

  const fetchPage = useCallback((requestedPage: number, signal: AbortSignal) => {
    const query = { region, page: requestedPage, page_size: PAGE_SIZE };
    if (personalized) return listRecommendedFestivals({ ...query, ...dateRange }, signal);
    if (popular) return listPopularFestivals(query, signal);
    if (recent && !searchQuery) return listRecentFestivals(query, signal);
    return listFestivals({ ...query, q: searchQuery || undefined, status: status || undefined }, signal);
  }, [dateRange, personalized, popular, recent, region, searchQuery, status]);

  useEffect(() => {
    if (!filtersReady) return;
    const restored = restoredList.current;
    if (restored && reloadTick === 0 && restored.region === region && restored.status === status
      && restored.dateRange === dateRange && restored.searchQuery === searchQuery) return;
    if (restored && lastList === restored) lastList = undefined;
    restoredList.current = null;
    const controller = new AbortController();
    let active = true;

    async function fetchFirstPage() {
      setLoading(true);
      setErrorMessage(null);
      try {
        const res = await fetchPage(1, controller.signal);
        if (!active) {
          return;
        }
        setItems(res.items);
        setTotal(res.total);
        setPage(res.page);
        if (popular) {
          setPopularFallback("fallback" in res && res.fallback === "recent" ? "recent" : null);
        }
      } catch (error) {
        if (!active || (error instanceof Error && error.name === "AbortError")) {
          return;
        }
        setItems([]);
        setTotal(0);
        setErrorMessage(
          error instanceof ApiError
            ? error.message
            : "축제 목록을 불러오지 못했어요",
        );
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    }

    fetchFirstPage();

    return () => {
      active = false;
      controller.abort();
      moreRequest.current?.abort();
      moreRequest.current = null;
    };
  }, [dateRange, fetchPage, popular, region, reloadTick, filtersReady, searchQuery, status]);

  useEffect(() => {
    if (!filtersReady || mode !== "sections") {
      return;
    }
    const controller = new AbortController();
    listPopularFestivals({ region, page: 1, page_size: 4 }, controller.signal)
      .then((result) => {
        setPopularItems(result.items.slice(0, 4));
        setPopularFallback(result.fallback);
      })
      .catch((error) => {
        if (!(error instanceof Error && error.name === "AbortError")) {
          setPopularItems([]);
          setPopularFallback(null);
        }
      });
    return () => controller.abort();
  }, [filtersReady, mode, region, reloadTick]);

  useEffect(() => {
    if (!filtersReady || mode !== "sections") return;
    const controller = new AbortController();
    listRecentFestivals({ region, page: 1, page_size: 4 }, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setRecentItems(result.items.slice(0, 4));
      })
      .catch(() => {
        if (!controller.signal.aborted) setRecentItems([]);
      });
    return () => controller.abort();
  }, [filtersReady, mode, region, reloadTick]);

  useEffect(() => {
    if (mode !== "sections" || !hasPersonalRecommendations) {
      return;
    }
    const controller = new AbortController();
    setPersonalLoadState("loading");
    listRecommendedFestivals({ page: 1, page_size: 4 }, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setPersonalItems(result.items.slice(0, 4));
        setPersonalLoadState("ready");
      })
      .catch((error) => {
        if (error instanceof Error && error.name === "AbortError") return;
        if (controller.signal.aborted) return;
        setPersonalItems([]);
        setPersonalLoadState("error");
      });
    return () => controller.abort();
  }, [hasPersonalRecommendations, mode, reloadTick]);
  const visiblePersonalItems = mode === "sections" && hasPersonalRecommendations ? personalItems : [];

  const cancelLoadMore = useCallback(() => {
    moreRequest.current?.abort();
    moreRequest.current = null;
    setLoadingMore(false);
  }, []);

  const handleLoadMore = useCallback(async () => {
    if (moreRequest.current) {
      return;
    }
    const controller = new AbortController();
    moreRequest.current = controller;
    const nextPage = page + 1;
    setLoadingMore(true);
    setErrorMessage(null);
    try {
      const res = await fetchPage(nextPage, controller.signal);
      if (controller.signal.aborted) return;
      setItems((prev) => [...prev, ...res.items]);
      setTotal(res.total);
      setPage(res.page);
    } catch (error) {
      if (controller.signal.aborted) return;
      setErrorMessage(
        error instanceof ApiError
          ? error.message
          : "추가 축제를 불러오지 못했어요",
      );
    } finally {
      if (moreRequest.current === controller) {
        moreRequest.current = null;
        setLoadingMore(false);
      }
    }
  }, [fetchPage, page]);

  const handleSearch = useCallback((event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const nextQuery = searchInput.trim();
    setSuggestionsOpen(false);
    cancelLoadMore();
    updateFilters({ region, status, searchQuery: nextQuery });
  }, [cancelLoadMore, region, searchInput, status, updateFilters]);

  const clearSearch = useCallback(() => {
    cancelLoadMore();
    setSearchInput("");
    updateFilters({ region, status, searchQuery: "" });
    setSuggestionsOpen(false);
    setSuggestions(null);
  }, [cancelLoadMore, region, status, updateFilters]);

  function applyDateRange(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const date_from = String(form.get("date_from") ?? "") || undefined;
    const date_to = String(form.get("date_to") ?? "") || undefined;
    if (date_from && date_to && (date_from > date_to ||
      Date.parse(date_to) - Date.parse(date_from) > 366 * 86_400_000)) {
      setDateError("시작일은 종료일 이하여야 하며, 최대 366일까지 선택할 수 있어요.");
      return;
    }
    setDateError(null);
    if (date_from === dateRange.date_from && date_to === dateRange.date_to) return;
    cancelLoadMore();
    setDateRange({ date_from, date_to });
  }

  const hasMore = items.length < total;
  const festivalSections = FESTIVAL_SECTION_ORDER
    .map((key) => ({
      key,
      ...FESTIVAL_SECTION_CONFIG[key],
      description:
        key === "popular" && popularFallback === "recent"
          ? "인기 지표 집계 중이라 최근 등록순으로 보여드려요."
          : FESTIVAL_SECTION_CONFIG[key].description,
      items: key === "popular"
        ? popularItems
        : key === "personal"
          ? visiblePersonalItems
          : key === "new"
            ? recentItems
            : items.slice(0, 4),
    }))
    .filter((section) => section.items.length > 0 ||
      (section.key === "personal" && hasPersonalRecommendations))
    .filter((section) => hasPersonalRecommendations || section.key !== "personal");

  return (
    <div className="space-y-4 px-4 py-4 md:space-y-7 md:px-8 md:py-8" onClickCapture={rememberListForDetail}>
      <TabPageHero
        title={
          mode === "list" ? (
            listTitle
          ) : (
            <>
              축제 <span className="text-brand">즐겨봐!</span>
            </>
          )
        }
        subtitle={
          mode === "list"
            ? popular && popularFallback === "recent"
              ? "참여 지표가 모여 최근 등록순으로 보여드려요."
              : recent && !searchQuery
                ? "최근 등록된 축제를 먼저 보여드려요."
                : "원하는 조건으로 축제를 살펴보세요!"
            : "지금 열리는 축제부터, 나에게 딱 맞는 축제까지!"
        }
        aside={
          <div className="relative h-14 w-[104px]">
            <Image
              src="/brand/festival-hero-compact.png"
              alt=""
              fill
              sizes="104px"
              className="object-contain object-right"
            />
          </div>
        }
      />

      <form
        role="search"
        aria-label="축제 검색"
        onSubmit={handleSearch}
        className="relative z-30 flex items-center gap-2"
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setSuggestionsOpen(false);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") setSuggestionsOpen(false);
        }}
      >
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">축제명 또는 장소 검색</span>
          <Search
            className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchInput}
            onChange={(event) => {
              setSearchInput(event.target.value);
              setSuggestions(null);
              setSuggestionsOpen(true);
            }}
            onFocus={() => setSuggestionsOpen(true)}
            placeholder="축제명·장소 검색"
            aria-label="축제명 또는 장소 검색"
            aria-controls={suggestionsOpen && suggestionQuery ? "festival-search-suggestions" : undefined}
            className="h-11 w-full rounded-input border border-line-light bg-surface pl-10 pr-9 text-sm text-ink shadow-sm outline-none placeholder:text-muted focus:border-brand [&::-webkit-search-cancel-button]:appearance-none [&::-webkit-search-decoration]:appearance-none"
          />
          {searchInput ? (
            <button
              type="button"
              onClick={clearSearch}
              aria-label="검색어 지우기"
              className="absolute right-2.5 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full text-muted hover:bg-surface-soft hover:text-ink"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : null}
        </label>
        <button
          type="submit"
          className="h-11 shrink-0 rounded-chip bg-brand px-4 text-sm font-extrabold text-surface shadow-sm"
        >
          검색
        </button>
        {suggestionsOpen && suggestionQuery ? (
          <div
            id="festival-search-suggestions"
            role="region"
            aria-label="축제 검색 추천 목록"
            aria-busy={suggestionsLoading}
            className="absolute inset-x-0 top-full z-30 mt-2 max-h-52 overflow-y-auto rounded-card-lg border border-line-light bg-surface p-2 shadow-xl"
          >
            {suggestionsLoading ? (
              <p role="status" className="px-3 py-2.5 text-xs font-semibold text-muted">검색 중이에요.</p>
            ) : suggestions?.failed ? (
              <p role="alert" className="px-3 py-2.5 text-xs font-semibold text-muted">검색 중 문제가 생겼어요. 잠시 후 다시 시도해 주세요.</p>
            ) : suggestions?.items.length ? (
              suggestions.items.map((festival) => (
                <Link
                  key={festival.festival_id}
                  href={`/festivals/${festival.festival_id}`}
                  onClick={() => {
                    saveExploreFilters({ region, status, searchQuery }, searchInput);
                    setSuggestionsOpen(false);
                  }}
                  className="flex w-full items-center justify-between gap-3 rounded-card px-3 py-2.5 text-left hover:bg-surface-muted focus-visible:bg-surface-muted"
                >
                  <span className="min-w-0">
                    <strong className="block truncate text-xs font-extrabold text-ink">{festival.name}</strong>
                    <span className="mt-0.5 block truncate text-[10px] text-muted">
                      {getRegionLabel(festival.region_code)} · {festival.venue_name ?? "장소 미정"}
                    </span>
                  </span>
                  <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                </Link>
              ))
            ) : (
              <p role="status" className="px-3 py-2.5 text-xs font-semibold text-muted">검색 조건에 맞는 축제가 없어요.</p>
            )}
          </div>
        ) : null}
      </form>

      {mode === "list" ? (
        <section aria-label="축제 필터" className="flex items-center gap-2">
          <label htmlFor="festival-region-select" className="sr-only">
            지역 선택
          </label>
          <select
            id="festival-region-select"
            aria-label="지역 선택"
            value={region}
            onChange={(event) => {
              const nextRegion = event.target.value as RegionFilter;
              if (nextRegion !== region) {
                cancelLoadMore();
                updateFilters({ region: nextRegion, status, searchQuery });
              }
            }}
            className="h-9 shrink-0 rounded-chip border border-line-light bg-surface px-3 text-xs font-semibold text-ink focus:border-brand focus:outline-none"
          >
            {REGION_OPTIONS.map((option) => (
              <option key={option.code} value={option.code}>
                {option.label}
              </option>
            ))}
          </select>

          {!personalized && !recent ? <div
            role="group"
            aria-label="축제 상태"
            className="no-scrollbar flex flex-1 items-center gap-1.5 overflow-x-auto py-0.5"
          >
            {STATUS_OPTIONS.map((option) => {
              const active = status === option.value;
              return (
                <button
                  key={option.label}
                  type="button"
                  aria-pressed={active}
                  onClick={() => {
                    if (option.value !== status) {
                      cancelLoadMore();
                      updateFilters({ region, status: option.value, searchQuery });
                    }
                  }}
                  className={
                    active
                      ? "shrink-0 rounded-chip bg-brand px-3 py-1.5 text-xs font-bold text-surface"
                      : "shrink-0 rounded-chip border border-line-light bg-surface px-3 py-1.5 text-xs font-semibold text-muted transition-colors hover:text-ink"
                  }
                >
                  {option.label}
                </button>
              );
            })}
          </div> : null}
        </section>
      ) : null}

      {mode === "list" && personalized ? (
        <form aria-label="추천 날짜 필터" onSubmit={applyDateRange}
          onReset={() => {
            setDateError(null);
            if (!dateRange.date_from && !dateRange.date_to) return;
            cancelLoadMore();
            setDateRange({});
          }}
          className="rounded-card border border-line-light bg-surface p-3">
          <div className="flex flex-wrap items-end gap-2">
            <label className="grid gap-1 text-xs font-semibold text-ink">
              시작일
              <input type="date" name="date_from" className={DATE_FIELD_CLASS} />
            </label>
            <label className="grid gap-1 text-xs font-semibold text-ink">
              종료일
              <input type="date" name="date_to" className={DATE_FIELD_CLASS} />
            </label>
            <button type="submit" className="h-9 rounded-chip bg-brand px-4 text-xs font-bold text-surface">날짜 적용</button>
            <button type="reset" className="h-9 rounded-chip px-2 text-xs font-semibold text-muted">초기화</button>
          </div>
          {dateError && <p role="alert" className="mt-2 text-xs font-semibold text-brand">{dateError}</p>}
        </form>
      ) : null}

      {loading ? (
        <div
          aria-label="축제 목록 불러오는 중"
          className={mode === "list" ? "grid grid-cols-2 gap-2" : "space-y-3"}
        >
          {[0, 1, 2, 3].map((skeleton) => (
            <div
              key={skeleton}
              className={`${mode === "list" ? "aspect-square" : "h-64"} animate-pulse rounded-card border border-line-light bg-surface`}
            />
          ))}
        </div>
      ) : errorMessage && items.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-3 rounded-card border border-line-light bg-surface px-4 py-12 text-center">
          <p className="text-sm font-semibold text-ink">{errorMessage}</p>
          <button
            type="button"
            onClick={() => setReloadTick((prev) => prev + 1)}
            className="inline-flex items-center gap-1.5 rounded-chip bg-brand px-4 py-2 text-xs font-bold text-surface"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>다시 시도</span>
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-card border border-line-light bg-surface px-4 py-12 text-center">
          <p className="text-sm font-semibold text-muted">
            {searchQuery ? `‘${searchQuery}’ 검색 결과가 없어요` : "조건에 맞는 축제가 없어요"}
          </p>
        </div>
      ) : (
        <div className="space-y-8">
          {mode === "list" || searchQuery ? (
            <section
              aria-label={searchQuery ? "축제 검색 결과" : `${listTitle} 목록`}
              className="space-y-3"
            >
              {searchQuery ? (
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-base font-extrabold text-ink">
                    ‘{searchQuery}’ 검색 결과
                  </h2>
                  <span className="text-xs font-semibold text-muted">총 {total}개</span>
                </div>
              ) : null}
              <div className="grid grid-cols-2 gap-x-2 gap-y-4 md:grid-cols-3 md:gap-5 lg:grid-cols-4">
              {items.map((item) => (
                <FestivalCard key={item.festival_id} item={item} />
              ))}
              </div>
            </section>
          ) : (
            festivalSections.map((section) => (
              <section key={section.key} className="space-y-3">
                <div className="flex items-end justify-between gap-3">
                  <div>
                    <h2 className="flex items-center gap-2 text-base font-extrabold tracking-tight text-ink">
                      <span className="h-4 w-1 rounded-chip bg-brand" aria-hidden="true" />
                      {section.title}
                    </h2>
                    {section.description ? (
                      <p className="ml-3.5 mt-1 text-xs text-muted">{section.description}</p>
                    ) : null}
                  </div>
                  <Link
                    href={`/festivals/all?section=${section.key}`}
                    className="shrink-0 text-xs font-bold text-muted hover:text-brand"
                  >
                    전체보기 ›
                  </Link>
                </div>
                {section.key === "personal" && section.items.length === 0 ? (
                  <p
                    role={personalLoadState === "error" ? "alert" : "status"}
                    className="rounded-card border border-line-light bg-surface px-4 py-6 text-center text-sm text-muted"
                  >
                    {personalLoadState === "loading"
                      ? "맞춤 축제를 불러오는 중이에요."
                      : personalLoadState === "error"
                        ? "맞춤 추천을 불러오지 못했어요. 잠시 후 다시 시도해 주세요."
                        : "취향에 맞는 축제가 아직 없어요."}
                  </p>
                ) : (
                  <FestivalCarousel items={section.items} ariaLabel={section.title} />
                )}
              </section>
            ))
          )}

          {errorMessage ? (
            <p className="text-center text-xs font-medium text-brand">
              {errorMessage}
            </p>
          ) : null}

          {hasMore ? (
            <div className="pt-1 text-center">
              <button
                type="button"
                onClick={handleLoadMore}
                disabled={loadingMore}
                className="w-full rounded-card border border-line-light bg-surface py-3 text-sm font-bold text-ink transition-colors hover:bg-surface-soft disabled:opacity-60"
              >
                {loadingMore ? "불러오는 중…" : "더 보기"}
              </button>
            </div>
          ) : null}
        </div>
      )}

      {mode === "sections" && preferenceStatus !== "completed" && preferenceStatus !== "loading" ? (
        <PreferenceSetupCta />
      ) : null}

    </div>
  );
}
