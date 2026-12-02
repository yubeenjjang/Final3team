"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CalendarDays,
  ChevronDown,
  ChevronRight,
  MapPin,
  RotateCcw,
  Search,
  ShieldCheck,
  TrainFront,
  Utensils,
  Users,
} from "lucide-react";
import { KakaoMap } from "@/components/KakaoMap";
import { OpenStreetMap } from "@/components/OpenStreetMap";
import { getKakaoJsKey } from "@/lib/kakao";
import {
  listFestivals,
  type FestivalListItem,
  type ListFestivalsQuery,
} from "@/features/festivals/explore/api";
import { formatFestivalPeriod } from "@/features/festivals/explore/dday";
import { getRegionLabel } from "@/features/festivals/explore/regions";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import {
  FACILITY_GROUPS,
  FACILITY_LABELS,
  FACILITY_SYMBOLS,
  getCrowdMap,
  getMapTrafficIncidents,
  getMetroStations,
  listMapFacilities,
  type FacilityGroup,
  type FacilityCategory,
  type MapCrowd,
  type CrowdMapResponse,
  type TrafficIncidentResponse,
  type MapFacility,
  type MetroStation,
} from "./api";
import { crowdColor, crowdPolygons, crowdStatusText, roadColor, roadLines } from "./crowdLayer";
import { activeTrafficIncidents, INCIDENT_LABELS, INCIDENT_SOURCES } from "./incidentLayer";
import { MULTI_AREA_COLOR, metroMarkerIcon, metroReasonText } from "./metroLayer";

type LocatedFestival = FestivalListItem & { lat: number; lng: number };

function hasLocation(festival: FestivalListItem): festival is LocatedFestival {
  return typeof festival.lat === "number" && typeof festival.lng === "number";
}

// 검색은 서버(A02 q)에서 한다. 기본 목록(진행 중·예정)만으로는 다른 축제를 찾을 수 없다.
const SEARCH_DEBOUNCE_MS = 300;
// A02는 쉼표로 여러 상태를 받지만 생성된 타입은 한 값만 허용해서 맞춰 준다 (explore/api.ts와 같은 방식)
const SEARCH_STATUSES = "ongoing,upcoming,ended" as ListFestivalsQuery["status"];

function formatDistance(distance: number): string {
  return distance < 1000
    ? `${Math.round(distance)}m`
    : `${(distance / 1000).toFixed(1)}km`;
}

interface FestivalMapViewProps {
  initialFestivalId?: string | null;
  initialGroup?: FacilityGroup;
  initialCategory?: FacilityCategory | "all";
}

export function FestivalMapView({
  initialFestivalId = null,
  initialGroup = "transport",
  initialCategory = "all",
}: FestivalMapViewProps = {}) {
  const [festivals, setFestivals] = useState<LocatedFestival[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialFestivalId);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [query, setQuery] = useState("");
  const [searchResults, setSearchResults] = useState<LocatedFestival[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchFailed, setSearchFailed] = useState(false);
  const [picked, setPicked] = useState<LocatedFestival | null>(null);
  const [facilityGroup, setFacilityGroup] = useState<FacilityGroup>(initialGroup);
  const [facilityCategory, setFacilityCategory] = useState<FacilityCategory | "all">(initialCategory);
  const [facilities, setFacilities] = useState<MapFacility[]>([]);
  const [facilitiesLoading, setFacilitiesLoading] = useState(true);
  const [crowd, setCrowd] = useState<MapCrowd | null>(null);
  const [crowdLoading, setCrowdLoading] = useState(true);
  const [crowdMap, setCrowdMap] = useState<CrowdMapResponse | null>(null);
  const [crowdMapLoading, setCrowdMapLoading] = useState(true);
  const [crowdLayerEnabled, setCrowdLayerEnabled] = useState(true);
  const [congestionMode, setCongestionMode] = useState(false);
  const [roadLayerEnabled, setRoadLayerEnabled] = useState(false);
  const [incidentLayerEnabled, setIncidentLayerEnabled] = useState(false);
  const [metroLayerEnabled, setMetroLayerEnabled] = useState(false);
  const [liveRefresh, setLiveRefresh] = useState(0);
  const [metroStations, setMetroStations] = useState<MetroStation[]>([]);
  const [metroStatus, setMetroStatus] = useState<"idle" | "loading" | "ok" | "error">("idle");
  const [selectedMetroId, setSelectedMetroId] = useState<string | null>(null);
  const [incidentResponse, setIncidentResponse] = useState<TrafficIncidentResponse | null>(null);
  const [incidentLoading, setIncidentLoading] = useState(false);
  const [kakaoLoadFailed, setKakaoLoadFailed] = useState(false);
  const handleKakaoLoadFailure = useCallback(() => setKakaoLoadFailed(true), []);
  const [festivalMenuOpen, setFestivalMenuOpen] = useState(false);
  const [selectedFacilityId, setSelectedFacilityId] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    listFestivals({ page: 1, page_size: 100 }, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        const located = result.items.filter(hasLocation);
        setFestivals(located);
        setSelectedId((current) => current ?? located[0]?.festival_id ?? null);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [attempt]);

  // 상세에서 넘어온 축제가 기본 목록(진행 중·예정)에 없으면 A03으로 받아 지도에 추가한다.
  useEffect(() => {
    if (loading || !initialFestivalId) return;
    if (festivals.some((festival) => festival.festival_id === initialFestivalId)) return;
    const controller = new AbortController();
    getFestivalDetail(initialFestivalId, controller.signal)
      .then((detail) => {
        if (controller.signal.aborted) return;
        const item: FestivalListItem = {
          festival_id: detail.festival_id,
          name: detail.name,
          region_code: detail.region_code,
          venue_name: detail.venue_name,
          lat: detail.lat,
          lng: detail.lng,
          start_date: detail.start_date,
          end_date: detail.end_date,
          event_status: detail.event_status,
          thumbnail_url: detail.thumbnail_url,
          image_credit: detail.image_credit,
          source: detail.source,
          last_synced_at: detail.last_synced_at,
        };
        if (hasLocation(item)) setPicked(item);
      })
      .catch(() => {
        // 찾을 수 없으면 기본 목록의 첫 축제를 그대로 보여 준다.
      });
    return () => controller.abort();
  }, [festivals, initialFestivalId, loading]);

  const trimmedQuery = query.trim().slice(0, 50);
  const visibleFestivals = trimmedQuery ? searchResults : festivals;

  // 지도에 찍는 축제 = 기본 목록 + 검색으로 고른 축제. 검색어를 칠 때마다 마커가 바뀌지 않게 한다.
  const mapFestivals = useMemo(
    () =>
      picked && !festivals.some((festival) => festival.festival_id === picked.festival_id)
        ? [...festivals, picked]
        : festivals,
    [festivals, picked],
  );

  const selected =
    mapFestivals.find((festival) => festival.festival_id === selectedId) ??
    mapFestivals[0];
  const selectedIdRef = useRef<string | null>(null);
  const selectedFestivalId = selected?.festival_id ?? null;
  useEffect(() => {
    if (!congestionMode || !selectedFestivalId) return;
    const timer = window.setInterval(() => {
      setCrowdMapLoading(true);
      setLiveRefresh((value) => value + 1);
    }, 5 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [congestionMode, selectedFestivalId]);
  useEffect(() => {
    selectedIdRef.current = selectedFestivalId;
  }, [selectedFestivalId]);
  const kakaoKey = getKakaoJsKey();

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    listMapFacilities({
      festivalId: selected.festival_id,
      lat: selected.lat,
      lng: selected.lng,
      group: facilityGroup,
      signal: controller.signal,
    })
      .then((items) => {
        if (!controller.signal.aborted) setFacilities(items);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFacilities([]);
      })
      .finally(() => {
        if (!controller.signal.aborted) setFacilitiesLoading(false);
      });
    return () => controller.abort();
  }, [facilityGroup, selected]);

  useEffect(() => {
    if (!selected || !congestionMode || (!crowdLayerEnabled && !roadLayerEnabled)) {
      return;
    }
    const controller = new AbortController();
    getCrowdMap(selected.festival_id, { population: crowdLayerEnabled, roads: roadLayerEnabled }, controller.signal)
      .then((value) => { if (!controller.signal.aborted) {
        setCrowdMap(value);
        const level = crowdLayerEnabled ? value.layers.population.features.find((feature) => feature.properties.status === "ok")?.properties.congest_level : null;
        const color = level === "여유" ? "green" : level === "보통" ? "yellow" : level === "약간 붐빔" ? "orange" : level === "붐빔" ? "red" : null;
        setCrowd(level && color ? { level, color } : null);
        setCrowdLoading(false);
      } })
      .catch(() => { if (!controller.signal.aborted) setCrowdMap(null); })
      .finally(() => { if (!controller.signal.aborted) { setCrowdMapLoading(false); setCrowdLoading(false); } });
    return () => controller.abort();
  }, [selected, congestionMode, crowdLayerEnabled, roadLayerEnabled, liveRefresh]);

  useEffect(() => {
    if (!selected || !congestionMode || !incidentLayerEnabled) return;
    const controller = new AbortController();
    getMapTrafficIncidents(selected.festival_id, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setIncidentResponse(value); })
      .catch(() => { if (!controller.signal.aborted) setIncidentResponse(null); })
      .finally(() => { if (!controller.signal.aborted) setIncidentLoading(false); });
    return () => controller.abort();
  }, [congestionMode, incidentLayerEnabled, selected, liveRefresh]);

  useEffect(() => {
    if (!selectedFestivalId || !congestionMode || !metroLayerEnabled) return;
    const controller = new AbortController();
    getMetroStations(selectedFestivalId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) {
        setMetroStations(value.is_mock ? value.stations.map((station) => ({ ...station,
          crowd: { ...station.crowd, status: "unavailable" as const, level: null, reason: "mock_data" } })) : value.stations);
        setMetroStatus("ok");
      } })
      .catch(() => { if (!controller.signal.aborted) setMetroStatus("error"); });
    return () => controller.abort();
  }, [selectedFestivalId, congestionMode, metroLayerEnabled, liveRefresh]);

  const selectFestival = useCallback((festival: LocatedFestival) => {
    setPicked(festival);
    setSelectedId(festival.festival_id);
    setFacilities([]);
    setFacilitiesLoading(true);
    setCrowd(null);
    setCrowdLoading(true);
    setCrowdMap(null);
    setCrowdMapLoading(true);
    setIncidentResponse(null);
    setMetroStations([]);
    setMetroStatus("loading");
    setSelectedMetroId(null);
    setIncidentLoading(true);
    setFestivalMenuOpen(false);
    setSelectedFacilityId(null);
  }, []);

  function selectFacilityGroup(group: FacilityGroup) {
    setFacilityGroup(group);
    setFacilityCategory("all");
    setFacilities([]);
    setFacilitiesLoading(true);
    setSelectedFacilityId(null);
  }

  function changeQuery(value: string) {
    setQuery(value);
    setSearching(Boolean(value.trim()));
    setSearchFailed(false);
  }

  useEffect(() => {
    if (!trimmedQuery) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      listFestivals(
        { q: trimmedQuery, status: SEARCH_STATUSES, sort: "-start_date", page: 1, page_size: 20 },
        controller.signal,
      )
        .then((result) => {
          if (controller.signal.aborted) return;
          const located = result.items.filter(hasLocation);
          setSearchFailed(false);
          setSearchResults(located);
          const first = located[0];
          if (first && first.festival_id !== selectedIdRef.current) selectFestival(first);
        })
        .catch(() => {
          // 서버 오류를 '결과 없음'으로 보이지 않게 따로 표시한다 (취소된 요청은 무시).
          if (controller.signal.aborted) return;
          setSearchResults([]);
          setSearchFailed(true);
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false);
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
    // 검색어가 바뀔 때만 다시 찾는다 (selectFestival은 setter만 쓴다)
  }, [trimmedQuery, selectFestival]);

  const groupOptions: Array<{
    key: FacilityGroup;
    label: string;
    Icon: typeof TrainFront;
  }> = [
    { key: "transport", label: "교통", Icon: TrainFront },
    { key: "food", label: "맛집·관광", Icon: Utensils },
    { key: "safety", label: "편의·안전", Icon: ShieldCheck },
  ];

  const visibleFacilities = useMemo(
    () =>
      facilityCategory === "all"
        ? facilities
        : facilities.filter((facility) => facility.category === facilityCategory),
    [facilities, facilityCategory],
  );
  // 렌더마다 새 배열을 넘기면 지도가 매번 다시 그려지므로 묶어 둔다.
  const kakaoMarkers = useMemo(
    () =>
      mapFestivals
        .map((festival) => ({ lat: festival.lat, lng: festival.lng, title: festival.name }))
        .concat(
          visibleFacilities.map((facility) => ({
            lat: facility.lat,
            lng: facility.lng,
            title: facility.name,
          })),
        ),
    [mapFestivals, visibleFacilities],
  );
  const selectedFacility = visibleFacilities.find(
    (facility) => facility.facility_id === selectedFacilityId,
  );
  const mapCenter = selectedFacility
    ? { lat: selectedFacility.lat, lng: selectedFacility.lng }
    : selected
      ? { lat: selected.lat, lng: selected.lng }
      : null;

  const crowdColorClass: Record<MapCrowd["color"], string> = {
    green: "bg-crowd-green text-ink",
    yellow: "bg-crowd-yellow text-ink",
    orange: "bg-crowd-orange text-ink",
    red: "bg-crowd-red text-ink",
  };
  const populationLayer = crowdMap?.layers.population;
  const shownCrowdPolygons = useMemo(() => congestionMode && crowdLayerEnabled ? crowdPolygons(crowdMap) : [], [congestionMode, crowdLayerEnabled, crowdMap]);
  const shownRoadLines = useMemo(() => congestionMode && roadLayerEnabled ? roadLines(crowdMap) : [], [congestionMode, roadLayerEnabled, crowdMap]);
  const shownIncidents = congestionMode && incidentLayerEnabled ? activeTrafficIncidents(incidentResponse) : [];
  const incidentMarkers = shownIncidents.map((item) => ({
    lat: item.lat, lng: item.lng, title: `교통 돌발 · ${INCIDENT_LABELS[item.type]}: ${item.title}`,
  }));
  const chooseMetro = useCallback((id: string) => setSelectedMetroId(id), []);
  const selectedMetro = metroStations.find((station) => station.station_id === selectedMetroId);
  const metroMarkers = useMemo(() => congestionMode && metroLayerEnabled ? metroStations.map((station) => ({
    lat: station.lat, lng: station.lng, title: `${station.name} · ${station.line} · ${station.crowd.status === "multiple" ? "주변 관측 구역 복수" : station.crowd.status === "ok" ? station.crowd.level : "판단 불가"}`,
    color: station.crowd.status === "multiple" ? MULTI_AREA_COLOR : station.crowd.status === "ok" && station.crowd.level ? crowdColor(station.crowd.level) : "var(--color-metro-unknown)",
    iconUrl: metroMarkerIcon(station.crowd.status === "ok" ? station.crowd.level : null, station.crowd.status === "multiple"),
    onClick: () => chooseMetro(station.station_id),
  })) : [], [congestionMode, metroLayerEnabled, metroStations, chooseMetro]);
  const visibleCrowdAreas = populationLayer?.features.filter((feature) => feature.properties.status === "ok") ?? [];

  const facilitySectionTitle: Record<FacilityGroup, string> = {
    transport: "주변 교통",
    food: "주변 맛집·관광",
    safety: "주변 편의·안전시설",
  };

  return (
    <div className="space-y-4 px-4 pb-4 pt-3">
      <section aria-label="지도 검색" className="relative z-30">
        <label className="relative block">
          <span className="sr-only">축제명 또는 장소 검색</span>
          <Search
            className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-muted"
            aria-hidden="true"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => changeQuery(event.target.value)}
            placeholder="축제명, 장소 검색"
            aria-label="축제명 또는 장소 검색"
            className="h-12 w-full rounded-input border border-line-light bg-surface pl-12 pr-4 text-sm font-semibold text-ink shadow-card placeholder:font-medium placeholder:text-muted focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/15"
          />
        </label>
        {trimmedQuery && !searching && visibleFestivals.length === 0 ? (
          <p
            role={searchFailed ? "alert" : "status"}
            className="absolute inset-x-0 top-14 z-30 rounded-card-lg border border-line-light bg-surface px-4 py-3 text-xs font-semibold text-muted shadow-xl"
          >
            {searchFailed
              ? "검색 중 문제가 생겼어요. 잠시 후 다시 시도해 주세요."
              : "검색 조건에 맞는 축제가 없어요."}
          </p>
        ) : null}
        {trimmedQuery && visibleFestivals.length > 0 ? (
          <div className="absolute inset-x-0 top-14 z-30 max-h-52 overflow-y-auto rounded-card-lg border border-line-light bg-surface p-2 shadow-xl">
            {visibleFestivals.map((festival) => (
              <button
                key={festival.festival_id}
                type="button"
                onClick={() => {
                  selectFestival(festival);
                  setQuery("");
                }}
                className="flex w-full items-center justify-between gap-3 rounded-card px-3 py-2.5 text-left hover:bg-surface-muted"
              >
                <span className="min-w-0">
                  <strong className="block truncate text-xs font-extrabold text-ink">{festival.name}</strong>
                  <span className="mt-0.5 block truncate text-[10px] text-muted">
                    {getRegionLabel(festival.region_code)} · {festival.venue_name ?? "장소 미정"}
                  </span>
                </span>
                <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
              </button>
            ))}
          </div>
        ) : null}
      </section>

      {loading ? (
        <div
          role="status"
          className="h-[360px] animate-pulse rounded-card-lg border border-line-light bg-surface-muted"
        >
          <span className="sr-only">축제 지도를 불러오는 중이에요.</span>
        </div>
      ) : failed ? (
        <div className="flex min-h-72 flex-col items-center justify-center gap-3 rounded-card-lg border border-line-light bg-surface px-4 text-center">
          <p className="text-sm font-semibold text-ink">축제 위치를 불러오지 못했어요.</p>
          <button
            type="button"
            onClick={() => {
              setLoading(true);
              setFailed(false);
              setAttempt((value) => value + 1);
            }}
            className="inline-flex items-center gap-1.5 rounded-chip bg-brand px-4 py-2 text-xs font-bold text-surface"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> 다시 시도
          </button>
        </div>
      ) : !selected ? (
        <div className="flex min-h-72 items-center justify-center rounded-card-lg border border-line-light bg-surface px-4 text-center text-sm font-semibold text-muted">
          {query ? "검색 조건에 맞는 축제가 없어요." : "지도에 표시할 축제 위치가 없어요."}
        </div>
      ) : (
        <>
          <section className="relative z-20 grid grid-cols-[minmax(0,1fr)_auto] gap-2" aria-label="선택한 축제와 혼잡도">
            <button
              type="button"
              aria-expanded={festivalMenuOpen}
              onClick={() => setFestivalMenuOpen((open) => !open)}
              className="flex min-w-0 items-center gap-2 rounded-input border border-line-light bg-surface px-3 py-2.5 text-left shadow-card"
            >
              <CalendarDays className="h-5 w-5 shrink-0 text-ink" aria-hidden="true" />
              <span className="min-w-0 flex-1">
                <strong className="block truncate text-xs font-extrabold text-ink">
                  {selected.name} ({getRegionLabel(selected.region_code)})
                </strong>
                <span className="mt-0.5 block truncate text-[9px] font-medium text-muted">
                  {formatFestivalPeriod(selected.start_date, selected.end_date)} · {selected.venue_name ?? "장소 미정"}
                </span>
              </span>
              <ChevronDown className="h-4 w-4 shrink-0 text-ink" aria-hidden="true" />
            </button>
            <button type="button" aria-label={congestionMode ? "통합 혼잡 지도 닫기" : "통합 혼잡 지도 보기"} aria-pressed={congestionMode} onClick={() => {
              if (congestionMode) {
                setCrowdMap(null);
                setCrowd(null);
                setCrowdLoading(false);
                setCrowdMapLoading(false);
              } else {
                setCrowdMapLoading(true);
              }
              setCongestionMode((value) => !value);
              if (!congestionMode) setLiveRefresh((value) => value + 1);
              setSelectedFacilityId(null);
            }} className="flex min-w-[104px] items-center justify-center gap-1.5 rounded-input border border-brand/20 bg-surface px-2.5 shadow-card">
              <Users className="h-4 w-4 shrink-0 text-brand" aria-hidden="true" />
              <span className="text-[10px] font-bold text-ink">{congestionMode ? "혼잡 지도 닫기" : "현재 혼잡도"}</span>
              <span
                className={`rounded-chip px-2 py-1 text-[10px] font-extrabold ${
                  crowd ? crowdColorClass[crowd.color] : "bg-surface-muted text-muted"
                }`}
              >
                {crowdLoading ? "확인 중" : crowd?.level ?? "정보 없음"}
              </span>
            </button>

            {festivalMenuOpen ? (
              <div className="absolute left-0 right-0 top-[calc(100%+8px)] z-30 max-h-64 overflow-y-auto rounded-card-lg border border-line-light bg-surface p-2 shadow-xl">
                {festivals.map((festival) => (
                  <button
                    key={festival.festival_id}
                    type="button"
                    onClick={() => selectFestival(festival)}
                    className="flex w-full items-center justify-between gap-2 rounded-card px-3 py-2.5 text-left hover:bg-surface-muted"
                  >
                    <span className="min-w-0">
                      <strong className="block truncate text-xs font-extrabold text-ink">{festival.name}</strong>
                      <span className="block truncate text-[10px] text-muted">
                        {getRegionLabel(festival.region_code)} · {festival.venue_name ?? "장소 미정"}
                      </span>
                    </span>
                    <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                  </button>
                ))}
              </div>
            ) : null}
          </section>

          <div className="grid grid-cols-3 rounded-panel bg-surface p-1 shadow-card" role="group" aria-label="지도 정보 종류">
            {groupOptions.map(({ key, label, Icon }) => {
              const active = facilityGroup === key;
              return (
                <button
                  key={key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => selectFacilityGroup(key)}
                  className={
                    active
                      ? "flex h-12 items-center justify-center gap-1.5 rounded-input bg-brand px-2 text-xs font-extrabold text-surface"
                      : "flex h-12 items-center justify-center gap-1.5 rounded-input px-2 text-xs font-bold text-ink"
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="truncate">{label}</span>
                </button>
              );
            })}
          </div>

          <div className="no-scrollbar -mx-4 flex gap-2 overflow-x-auto px-4 pb-1" role="group" aria-label="세부 시설 종류">
            <button
              type="button"
              aria-pressed={facilityCategory === "all"}
              onClick={() => {
                setFacilityCategory("all");
                setSelectedFacilityId(null);
              }}
              className={
                facilityCategory === "all"
                  ? "shrink-0 rounded-chip border border-brand bg-brand-soft px-4 py-2 text-xs font-extrabold text-brand"
                  : "shrink-0 rounded-chip border border-line-light bg-surface px-4 py-2 text-xs font-bold text-muted"
              }
            >
              전체
            </button>
            {FACILITY_GROUPS[facilityGroup].map((category) => (
              <button
                key={category}
                type="button"
                aria-pressed={facilityCategory === category}
                onClick={() => {
                  setFacilityCategory(category);
                  setSelectedFacilityId(null);
                }}
                className={
                  facilityCategory === category
                    ? "shrink-0 rounded-chip border border-brand bg-brand-soft px-4 py-2 text-xs font-extrabold text-brand"
                    : "shrink-0 rounded-chip border border-line-light bg-surface px-4 py-2 text-xs font-bold text-muted"
                }
              >
                <span className="mr-1">{FACILITY_SYMBOLS[category]}</span>
                {FACILITY_LABELS[category]}
              </button>
            ))}
          </div>

          <section aria-label="축제 위치 지도" className="relative">
            {congestionMode ? <div className="mb-2 flex flex-wrap items-center gap-2" role="group" aria-label="통합 혼잡 지도 레이어">
              <button type="button" aria-pressed={crowdLayerEnabled} onClick={() => {
                const next = !crowdLayerEnabled;
                if (next || roadLayerEnabled) setCrowdMapLoading(true);
                else {
                  setCrowdMap(null);
                  setCrowdMapLoading(false);
                }
                setCrowdLayerEnabled(next);
              }}
                className={crowdLayerEnabled ? "rounded-chip bg-brand px-3 py-2 text-xs font-bold text-surface" : "rounded-chip border border-line-light px-3 py-2 text-xs font-bold text-muted"}>
                인파 혼잡 {crowdLayerEnabled ? "켜짐" : "꺼짐"}
              </button>
              <button type="button" aria-pressed={roadLayerEnabled} onClick={() => {
                const next = !roadLayerEnabled;
                if (next || crowdLayerEnabled) setCrowdMapLoading(true);
                else {
                  setCrowdMap(null);
                  setCrowdMapLoading(false);
                }
                setRoadLayerEnabled(next);
              }}
                className={roadLayerEnabled ? "rounded-chip bg-brand px-3 py-2 text-xs font-bold text-surface" : "rounded-chip border border-line-light px-3 py-2 text-xs font-bold text-muted"}>
                차량 도로 소통 {roadLayerEnabled ? "켜짐" : "꺼짐"}
              </button>
              <button type="button" aria-pressed={incidentLayerEnabled} onClick={() => {
                if (!incidentLayerEnabled) {
                  setIncidentLoading(true);
                  setIncidentResponse(null);
                }
                setIncidentLayerEnabled((value) => !value);
              }}
                className={incidentLayerEnabled ? "rounded-chip bg-brand px-3 py-2 text-xs font-bold text-surface" : "rounded-chip border border-line-light px-3 py-2 text-xs font-bold text-muted"}>
                교통 돌발 {incidentLayerEnabled ? "켜짐" : "꺼짐"}
              </button>
              <button type="button" aria-pressed={metroLayerEnabled} onClick={() => {
                if (!metroLayerEnabled) { setMetroStatus("loading"); setMetroStations([]); }
                else { setSelectedMetroId(null); }
                setMetroLayerEnabled((value) => !value);
              }} className={metroLayerEnabled ? "rounded-chip bg-brand px-3 py-2 text-xs font-bold text-surface" : "rounded-chip border border-line-light px-3 py-2 text-xs font-bold text-muted"}>
                지하철 {metroLayerEnabled ? "켜짐" : "꺼짐"}
              </button>
              <button type="button" aria-label="실시간 정보 다시 조회" onClick={() => {
                setCrowdMapLoading(true);
                setLiveRefresh((value) => value + 1);
              }}
                className="inline-flex items-center gap-1 rounded-chip border border-line-light px-3 py-2 text-xs font-bold text-muted">
                <RotateCcw className="h-3 w-3" aria-hidden="true" /> 다시 조회
              </button>
              <span className="text-[10px] text-muted">{!crowdMapLoading && (
                (crowdLayerEnabled && populationLayer?.status === "unavailable" && !populationLayer.reason) ||
                (roadLayerEnabled && crowdMap?.layers.road_traffic?.status === "unavailable" && !crowdMap.layers.road_traffic.reason)
              ) ? "서울시 실시간 데이터 조회 실패 · 다시 조회" : "관측 구역 밖은 정보 없음"}</span>
            </div> : null}
            <div className="relative">
              {kakaoKey && !kakaoLoadFailed ? (
                <KakaoMap
                  center={mapCenter ?? { lat: selected.lat, lng: selected.lng }}
                  onLoadFailure={handleKakaoLoadFailure}
                  markers={kakaoMarkers}
                  crowdPolygons={shownCrowdPolygons}
                  roadLines={shownRoadLines}
                  incidentMarkers={incidentMarkers}
                  metroMarkers={metroMarkers}
                  fitBounds={false}
                  level={congestionMode && metroLayerEnabled ? 6 : 5}
                  className="h-[360px] w-full"
                />
              ) : (
                <OpenStreetMap
                  center={mapCenter ?? { lat: selected.lat, lng: selected.lng }}
                  title={selectedFacility?.name ?? selected.name}
                  markers={[
                    ...mapFestivals.map((festival) => ({
                      lat: festival.lat,
                      lng: festival.lng,
                      title: festival.name,
                    })),
                    ...visibleFacilities.map((facility) => ({
                      lat: facility.lat,
                      lng: facility.lng,
                      title: facility.name,
                      label: FACILITY_SYMBOLS[facility.category],
                    })),
                    ...incidentMarkers.map((item) => ({ ...item, label: "!" })),
                    ...metroMarkers.map((item) => ({ ...item, title: item.title ?? "지하철역", label: "🚇" })),
                  ]}
                  crowdPolygons={shownCrowdPolygons}
                  roadLines={shownRoadLines}
                  className="h-[320px] w-full"
                />
              )}
              <span className="pointer-events-none absolute left-3 top-3 z-10 rounded-chip bg-surface/95 px-3 py-1.5 text-[11px] font-extrabold text-ink shadow-card backdrop-blur-sm">
                {facilitiesLoading
                  ? "주변 시설 확인 중"
                  : `${FACILITY_LABELS[FACILITY_GROUPS[facilityGroup][0]]} 등 ${facilities.length}곳`}
              </span>
            </div>
          </section>

          {congestionMode && metroLayerEnabled ? <section aria-label="지하철역 주변 인파 혼잡도" className="rounded-card border border-line-light bg-surface p-3 text-xs">
            <strong className="font-extrabold">지하철역 주변 인파 혼잡도</strong>
            <div className="mt-2 flex flex-wrap gap-3" aria-label="지하철역 주변 인파 혼잡도 범례">
              {(["여유", "보통", "약간 붐빔", "붐빔"] as const).map((level) => <span key={level} className="inline-flex items-center gap-1"><span className="h-3 w-3 rounded-full" style={{ backgroundColor: crowdColor(level) }} />{level}</span>)}
              <span className="inline-flex items-center gap-1"><span className="h-3 w-3 rounded-full" style={{ backgroundColor: MULTI_AREA_COLOR }} />복수 관측 구역</span>
              <span className="inline-flex items-center gap-1"><span className="h-3 w-3 rounded-full" style={{ backgroundColor: "var(--color-metro-unknown)" }} />판단 불가</span>
            </div>
            <p className="mt-2 text-[10px] text-muted">서울시 공식 관측 구역의 실시간 인파 정보이며, 지하철역 내부 및 승강장 혼잡도와는 다를 수 있습니다.</p>
            {metroStations.some((station) => station.crowd.last_success_used) ? <p className="mt-2 font-bold text-orange-700">최신 조회 실패 · 마지막 관측 정보 표시 중</p> : null}
            {metroStatus === "loading" ? <p className="mt-2">지하철역 확인 중</p> : metroStatus === "error" ? <p className="mt-2">지하철역 정보를 불러오지 못했어요.</p> : metroStations.length ? <div className="mt-2 flex flex-wrap gap-1">{metroStations.map((station) => <button key={station.station_id} type="button" onClick={() => chooseMetro(station.station_id)} className="rounded-chip border border-line-light px-2 py-1" aria-pressed={selectedMetroId === station.station_id}><span className="mr-1 inline-block h-2.5 w-2.5 rounded-full" style={{ backgroundColor: station.crowd.status === "multiple" ? MULTI_AREA_COLOR : station.crowd.status === "ok" && station.crowd.level ? crowdColor(station.crowd.level) : "var(--color-metro-unknown)" }} />{station.name} {station.line}</button>)}</div> : <p className="mt-2">반경 1km에 표시할 역이 없어요.</p>}
            {selectedMetro ? <div className="mt-3 rounded-card bg-surface-muted p-3" aria-label="선택한 지하철역 상세">
              <strong>{selectedMetro.name} · {selectedMetro.line}</strong>
              {selectedMetro.crowd.last_success_used ? <p className="mt-2 font-bold text-orange-700">최신 조회 실패 · 마지막 관측 정보 표시 중</p> : null}
              {selectedMetro.crowd.status === "ok" ? <div className="mt-2 space-y-1"><p>역 주변 인파 혼잡: <b>{selectedMetro.crowd.level}</b></p><p>공식 관측 구역: {selectedMetro.crowd.area_name} ({selectedMetro.crowd.area_code}) · 역에서 폴리곤까지 {selectedMetro.crowd.area_distance_m?.toLocaleString()}m</p><p>구역 전체 추정 인구 {selectedMetro.crowd.population_min?.toLocaleString()}~{selectedMetro.crowd.population_max?.toLocaleString()}명</p><p>관측 {selectedMetro.crowd.observed_at ? new Date(selectedMetro.crowd.observed_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" }) : "시각 없음"}</p><p className="text-[10px] text-muted">추정 인구는 관측 구역 전체 인구이며 역 이용객 수가 아니에요. 250m 이내 주변 구역의 인파이며 역 내부 혼잡도가 아니에요.</p></div> : selectedMetro.crowd.status === "unavailable" ? <div className="mt-2"><p>혼잡 상태: 판단 불가 · {metroReasonText(selectedMetro.crowd.reason)}</p><p className="text-[10px] text-muted">서울시 공식 관측 구역의 최신 인파 데이터가 있는 역에서만 등급을 표시합니다. 회색은 혼잡하지 않다는 뜻이 아니에요.</p></div> : null}
              {selectedMetro.crowd.status === "multiple" ? <div className="mt-2 space-y-2">
                <p className="font-bold">주변 공식 관측 구역이 여러 곳입니다. 단일 혼잡 등급을 적용하지 않습니다.</p>
                {(selectedMetro.crowd.areas ?? []).map((area) => <div key={area.area_code} className="rounded-card border border-line-light bg-surface p-2">
                  <p className="font-bold">{area.area_name} ({area.area_code}) · 역에서 폴리곤까지 {area.distance_m.toLocaleString()}m</p>
                  <p>{area.within_radius ? "역 반경 250m 이내" : "250m 반경 밖의 경쟁 후보"}</p>
                  {area.status === "ok" ? <p>공식 혼잡 등급: {area.level} · 구역 전체 추정 인구 {area.population_min?.toLocaleString()}~{area.population_max?.toLocaleString()}명 · 관측 {area.observed_at ? new Date(area.observed_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" }) : "시각 없음"}</p> : <p>공식 인파 정보: {metroReasonText(area.reason)}</p>}
                  {area.last_success_used ? <p className="font-bold text-orange-700">최신 조회 실패 · 마지막 관측 정보 표시 중</p> : null}
                </div>)}
                <p className="text-[10px] text-muted">각 관측 구역 전체의 인파이며 역 내부·승강장 혼잡도가 아니에요. 구역별 값을 합산하거나 평균하지 않았습니다.</p>
              </div> : null}
              <p className="mt-2 text-[10px] text-muted">출처: 서울시 실시간 도시데이터</p>
            </div> : null}
          </section> : null}

          {congestionMode && roadLayerEnabled ? <section aria-label="차량 도로 소통 정보" className="rounded-card border border-line-light bg-surface p-3 text-xs">
            {crowdMap?.layers.road_traffic?.last_success_used ? <p className="mb-2 font-bold text-orange-700">최신 조회 실패 · 마지막 관측 정보 표시 중</p> : null}
            <div className="mb-2 flex gap-3" aria-label="차량 도로 소통 범례">
              {(["원활", "서행", "정체"] as const).map((level) => <span key={level} className="inline-flex items-center gap-1"><span className="h-1 w-5 rounded-full shadow-[0_0_0_1px_white]" style={{ backgroundColor: roadColor(level) }} />{level}</span>)}
            </div>
            <p>{shownRoadLines.length ? `선택한 축제 주변 도로 ${shownRoadLines.length}개 링크의 차량 소통 정보입니다.` :
              crowdMapLoading ? "도로 정보 확인 중" : crowdMap?.layers.road_traffic?.status === "stale" ? "도로 관측 정보가 오래되어 표시하지 않았어요." : crowdMap?.layers.road_traffic?.status === "unavailable" && !crowdMap.layers.road_traffic.reason ? "서울시 도로 소통 정보를 가져오지 못했어요. 잠시 후 다시 조회해 주세요." : "표시할 도로 소통 정보가 없어요."}</p>
            {shownRoadLines.length ? <p className="mt-1">도로 섹션 기준 {new Date(shownRoadLines[0].observedAt).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" })}</p> : null}
            <p className="mt-1 text-[10px] text-muted">출처: 서울시 실시간 도시데이터 · 도로 섹션 기준 시각이며 서울 전체 도로를 뜻하지 않아요.</p>
          </section> : null}

          {congestionMode && incidentLayerEnabled ? <section aria-label="교통 돌발 정보" className="rounded-card border border-line-light bg-surface p-3 text-xs">
            <strong className="font-extrabold text-ink">교통 돌발 · 축제 반경 2km</strong>
            {incidentLoading ? <p className="mt-2">교통 돌발 정보 확인 중</p> : shownIncidents.length ? (
              <ul className="mt-2 space-y-2">{shownIncidents.map((item, index) => (
                <li key={`${item.source}-${item.lat}-${item.lng}-${index}`}>
                  <span className="mr-2 rounded-chip bg-red-600 px-2 py-0.5 font-bold text-white">{INCIDENT_LABELS[item.type]}</span>
                  <strong>{item.title}</strong> · 약 {formatDistance(item.distance_m)} · {INCIDENT_SOURCES[item.source]}
                </li>
              ))}</ul>
            ) : <p className="mt-2">{incidentResponse?.is_mock ? "교통 돌발 실데이터가 연결되지 않았어요." : incidentResponse?.status === "stale" ? "교통 돌발 정보가 오래되어 표시하지 않았어요." : incidentResponse?.status === "ok" ? "현재 표시할 교통 돌발이 없어요." : "교통 돌발 정보를 확인할 수 없어요."}</p>}
            {shownIncidents.length && incidentResponse?.observed_at ? <p className="mt-2 text-[10px] text-muted">확인 시각: {new Date(incidentResponse.observed_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" })}</p> : null}
            <p className="mt-1 text-[10px] text-muted">사건 제공 좌표 기준 · 도로 통제나 이동 경로 영향은 별도 확인이 필요해요.</p>
          </section> : null}

          {congestionMode && crowdLayerEnabled ? <section aria-label="인파 혼잡 관측 정보" className="rounded-card border border-line-light bg-surface p-3 text-xs">
            {populationLayer?.last_success_used ? <p className="mb-2 font-bold text-orange-700">최신 조회 실패 · 마지막 관측 정보 표시 중</p> : null}
            <div className="mb-2 flex flex-wrap gap-x-3 gap-y-1" aria-label="인파 혼잡 범례">
              {(["여유", "보통", "약간 붐빔", "붐빔"] as const).map((level) => (
                <span key={level} className="inline-flex items-center gap-1"><span className="h-3 w-3 rounded-sm" style={{ backgroundColor: crowdColor(level) }} />{level}</span>
              ))}
            </div>
            {crowdMapLoading ? <p>인파 관측 정보 확인 중</p> : visibleCrowdAreas.length ? (
              <ul className="space-y-1">{visibleCrowdAreas.map((feature) => (
                <li key={feature.properties.area_code}>
                  <strong>{feature.properties.area_name}</strong> · {feature.properties.congest_level} · 추정 {feature.properties.population_min?.toLocaleString()}~{feature.properties.population_max?.toLocaleString()}명 · 관측 {feature.properties.observed_at ? new Date(feature.properties.observed_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" }) : "시각 없음"}
                </li>
              ))}</ul>
            ) : <p>{crowdMap ? crowdStatusText(populationLayer!.status, populationLayer?.reason) : "인파 지도를 불러오지 못했어요."}</p>}
            <p className="mt-2 text-[10px] text-muted">출처: 서울시 실시간 도시데이터 · 관측 구역의 인파이며 행사장 내부 혼잡과 다를 수 있어요.</p>
          </section> : null}

          <section aria-label="주변 시설 목록" className="-mx-4 rounded-t-[28px] border-t border-line-light bg-surface px-4 pb-2 pt-3 shadow-[0_-8px_24px_rgba(52,53,54,0.08)]">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <span className="h-6 w-1.5 shrink-0 rounded-chip bg-brand" aria-hidden="true" />
                <h2 className="truncate text-lg font-black text-ink">{facilitySectionTitle[facilityGroup]}</h2>
                <span className="shrink-0 text-xs font-semibold text-muted">
                  ({facilitiesLoading ? "…" : `${visibleFacilities.length}곳`})
                </span>
              </div>
              <span className="shrink-0 rounded-chip border border-line-light px-3 py-1.5 text-[10px] font-bold text-muted">거리순</span>
            </div>

            {facilitiesLoading ? (
              <div role="status" className="mt-3 space-y-2">
                {[0, 1, 2].map((item) => (
                  <div key={item} className="h-16 animate-pulse rounded-card bg-surface-muted" />
                ))}
              </div>
            ) : visibleFacilities.length === 0 ? (
              <p className="py-10 text-center text-xs font-semibold text-muted">선택한 종류의 주변 시설 정보가 없어요.</p>
            ) : (
              <ul className="mt-3 space-y-2">
                {visibleFacilities
                  .slice()
                  .sort((left, right) => left.distance_m - right.distance_m)
                  .map((facility) => (
                    <li key={facility.facility_id}>
                      <button
                        type="button"
                        aria-label={`${facility.name} 지도에서 보기`}
                        aria-pressed={selectedFacilityId === facility.facility_id}
                        onClick={() => setSelectedFacilityId(facility.facility_id)}
                        className={`flex w-full items-center gap-3 rounded-card border px-3 py-3 text-left shadow-sm transition-colors ${
                          selectedFacilityId === facility.facility_id
                            ? "border-brand bg-brand-soft/40"
                            : "border-line-light bg-surface hover:border-brand/40"
                        }`}
                      >
                        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-card bg-brand-soft text-sm font-black text-brand">
                          {FACILITY_SYMBOLS[facility.category]}
                        </span>
                        <span className="min-w-0 flex-1">
                          <strong className="block truncate text-sm font-extrabold text-ink">{facility.name}</strong>
                          <span className="mt-1 flex items-center gap-1 text-[11px] font-medium text-muted">
                            <MapPin className="h-3 w-3 shrink-0" aria-hidden="true" />
                            축제장에서 {formatDistance(facility.distance_m)} · {FACILITY_LABELS[facility.category]}
                          </span>
                        </span>
                        {facilityGroup === "safety" ? (
                          <span className="shrink-0 rounded-chip bg-crowd-green/30 px-2 py-1 text-[10px] font-bold text-ink">운영 중</span>
                        ) : null}
                        <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                      </button>
                    </li>
                  ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
