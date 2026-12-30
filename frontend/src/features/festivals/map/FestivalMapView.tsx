"use client";

import { listPickerFestivals, festivalPickerState } from "@/features/festivals/explore/festivalPickerOrder";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CalendarDays,
  ChevronDown,
  ChevronRight,
  MapPin,
  Plus,
  RotateCcw,
  Search,
  ShieldCheck,
  BedDouble,
  TrainFront,
  Users,
} from "lucide-react";
import { KakaoMap, type KakaoMapArea, type KakaoMapMarker, type KakaoMapPoint, type KakaoMapStyledPolyline, type MapViewport } from "@/components/KakaoMap";
import { OpenStreetMap } from "@/components/OpenStreetMap";
import { getKakaoJsKey } from "@/lib/kakao";
import type { FestivalListItem } from "@/features/festivals/explore/api";
import { formatFestivalPeriod } from "@/features/festivals/explore/dday";
import { getRegionLabel } from "@/features/festivals/explore/regions";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import { formatDateTimeShort } from "@/features/festivals/live-info/liveInfoUtils";
import { MAP_PALETTE } from "@/lib/mapPalette";
import {
  FACILITY_GROUPS,
  FACILITY_LABELS,
  FACILITY_SYMBOLS,
  getCrowdMap,
  getMapTrafficIncidents,
  getMapCrowd,
  getFacilityStatus,
  listMapFacilities,
  type MapFacilitiesResult,
  type FacilityGroup,
  type FacilityCategory,
  type AvailableMapCrowd,
  type MapCrowd,
  type MapFacility,
  type CrowdMapResponse,
  type TrafficIncidentResponse,
} from "./api";
import { crowdPolygons, roadLines } from "./crowdLayer";
import { activeTrafficIncidents, INCIDENT_LABELS, INCIDENT_SOURCES } from "./incidentLayer";

import type { MeetingMapPlace } from "./selection";

type LocatedFestival = FestivalListItem & { lat: number; lng: number };

function hasLocation(festival: FestivalListItem): festival is LocatedFestival {
  return typeof festival.lat === "number" && typeof festival.lng === "number";
}

// 검색은 서버(A02 q)에서 한다. 기본 목록(진행 중·예정)만으로는 다른 축제를 찾을 수 없다.
const SEARCH_DEBOUNCE_MS = 300;
const FACILITY_LIST_PAGE_SIZE = 6;
// A02는 쉼표로 여러 상태를 받지만 생성된 타입은 한 값만 허용해서 맞춰 준다 (explore/api.ts와 같은 방식)
const CROWD_LEGEND = [
  { label: "여유", className: "bg-crowd-green" },
  { label: "보통", className: "bg-crowd-yellow" },
  { label: "약간 붐빔", className: "bg-crowd-orange" },
  { label: "붐빔", className: "bg-crowd-red" },
] as const;
const CROWD_MAP_COLOR: Record<AvailableMapCrowd["color"], string> = {
  green: MAP_PALETTE.crowdGreen,
  yellow: MAP_PALETTE.crowdYellow,
  orange: MAP_PALETTE.crowdOrange,
  red: MAP_PALETTE.crowdRed,
};

function formatDistance(distance: number): string {
  return distance < 1000
    ? `${Math.round(distance)}m`
    : `${(distance / 1000).toFixed(1)}km`;
}

function estimateWalkingMinutes(distance: number): number {
  return Math.max(1, Math.ceil(distance / 80));
}

function getPathCenter(
  paths: Array<Array<{ lat: number; lng: number }>>,
): { lat: number; lng: number } | null {
  const points = paths[0];
  if (!points?.length) return null;
  return points.reduce(
    (center, point) => ({ lat: center.lat + point.lat / points.length, lng: center.lng + point.lng / points.length }),
    { lat: 0, lng: 0 },
  );
}

function getFacilitySourceLabel(source?: string | null): string | null {
  if (!source) return null;
  if (source === "kakao_local") return "카카오 장소 검색";
  if (source.startsWith("seoul_")) return "서울 공공데이터";
  return "공공·제휴 데이터";
}

const FACILITY_EXTRA_LABELS: Record<string, string> = {
  phone: "전화번호",
  telephone: "전화번호",
  tel: "전화번호",
  opening_hours: "운영시간",
  operating_hours: "운영시간",
  line: "노선",
  capacity: "수용 정보",
};

interface FestivalMapViewProps {
  initialMeetingPlace?: MeetingMapPlace | null;
  initialFestivalId?: string | null;
  initialGroup?: FacilityGroup;
  initialCategory?: FacilityCategory | "all";
}

const DEFAULT_MAP_FESTIVAL_ID = "fst_01M835BMB1QD1DFYQEN3GR8FVK";
const DEFAULT_MAP_FESTIVAL_NAME = "청계천의 빛";

function defaultMapFestival(festivals: LocatedFestival[]): LocatedFestival | undefined {
  return festivals.find((festival) => festival.festival_id === DEFAULT_MAP_FESTIVAL_ID)
    ?? festivals.find((festival) => festival.name.trim() === DEFAULT_MAP_FESTIVAL_NAME)
    ?? festivals[0];
}

export function FestivalMapView({
  initialMeetingPlace = null,
  initialFestivalId = null,
  initialGroup = "transport",
  initialCategory = "all",
}: FestivalMapViewProps = {}) {
  const [showMeetingPlace, setShowMeetingPlace] = useState(Boolean(initialMeetingPlace));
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
  const [facilitiesResult, setFacilitiesResult] = useState<MapFacilitiesResult | null>(null);
  const [crowd, setCrowd] = useState<MapCrowd | null>(null);
  const [crowdLoading, setCrowdLoading] = useState(true);
  const [crowdAttempt, setCrowdAttempt] = useState(0);
  const [crowdOpen, setCrowdOpen] = useState(false);
  const [selectedCrowdZoneName, setSelectedCrowdZoneName] = useState<string | null>(null);
  const [crowdLayerEnabled, setCrowdLayerEnabled] = useState(true);
  const [roadLayerEnabled, setRoadLayerEnabled] = useState(false);
  const [roadViewport, setRoadViewport] = useState<MapViewport>();
  const handleViewportChange = useCallback((viewport: MapViewport) => {
    const { south, west, north, east } = viewport;
    if (!Object.values(viewport).every(Number.isFinite) || south >= north || west >= east) return;
    setRoadViewport((previous) => previous?.south === south && previous.west === west
      && previous.north === north && previous.east === east ? previous : viewport);
  }, []);
  const [incidentLayerEnabled, setIncidentLayerEnabled] = useState(false);
  const [roadCrowdMap, setRoadCrowdMap] = useState<CrowdMapResponse | "error" | null>(null);
  const [incidents, setIncidents] = useState<TrafficIncidentResponse | "error" | null>(null);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);
  const [festivalMenuOpen, setFestivalMenuOpen] = useState(false);
  const [festivalMarkerSelected, setFestivalMarkerSelected] = useState(false);
  const [selectedFacilityId, setSelectedFacilityId] = useState<string | null>(null);
  const [selectedClusterId, setSelectedClusterId] = useState<string | null>(null);
  const [mapFocus, setMapFocus] = useState<KakaoMapPoint>();
  const [visibleFacilityCount, setVisibleFacilityCount] = useState(FACILITY_LIST_PAGE_SIZE);
  const festivalInfoRef = useRef<HTMLElement | null>(null);
  const incidentPanelRef = useRef<HTMLElement | null>(null);
  const selectedFacilityRowRef = useRef<HTMLLIElement | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    listPickerFestivals({}, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        const located = result.filter(hasLocation);
        setFestivals(located);
        setSelectedId((current) => current ?? defaultMapFestival(located)?.festival_id ?? null);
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
      .then((result) => {
        if (controller.signal.aborted) return;
        setFacilities(result.items);
        setFacilitiesResult(result);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setFacilities([]);
        setFacilitiesResult({ items: [], status: "unavailable" });
      })
      .finally(() => {
        if (!controller.signal.aborted) setFacilitiesLoading(false);
      });
    return () => controller.abort();
  }, [facilityGroup, selected]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    let refreshing = false;
    let lastAttempt = 0;
    const refreshInterval = 5 * 60_000;
    const refresh = () => {
      if (controller.signal.aborted || document.hidden || refreshing) return;
      refreshing = true;
      lastAttempt = Date.now();
      setCrowdLoading(true);
      return getMapCrowd(selected.festival_id, controller.signal)
        .then((value) => {
          if (!controller.signal.aborted) setCrowd(value);
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setCrowd({
              available: false,
              reason: "조회 지연",
              message: "혼잡 정보를 불러오지 못했어요. 잠시 후 다시 확인해 주세요.",
            });
          }
        })
        .finally(() => {
          refreshing = false;
          if (!controller.signal.aborted) setCrowdLoading(false);
        });
    };
    queueMicrotask(() => {
      if (!controller.signal.aborted) {
        setCrowd(null);
        void refresh();
      }
    });
    const timer = window.setInterval(() => void refresh(), refreshInterval);
    const onVisible = () => {
      if (Date.now() - lastAttempt >= refreshInterval) void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [crowdAttempt, selected]);

  useEffect(() => {
    if (!selected || !roadLayerEnabled) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      getCrowdMap(selected.festival_id, { population: false, roads: true }, controller.signal, roadViewport)
        .then((value) => { if (!controller.signal.aborted) setRoadCrowdMap(value); })
        .catch(() => { if (!controller.signal.aborted) setRoadCrowdMap("error"); });
    }, roadViewport ? 250 : 0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [roadLayerEnabled, roadViewport, selected]);

  useEffect(() => {
    if (!selectedFestivalId || !incidentLayerEnabled) return;
    const controller = new AbortController();
    getMapTrafficIncidents(selectedFestivalId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setIncidents(value); })
      .catch(() => { if (!controller.signal.aborted) setIncidents("error"); });
    return () => controller.abort();
  }, [incidentLayerEnabled, selectedFestivalId]);

  function toggleIncidentLayer() {
    setIncidents(null);
    setSelectedIncidentId(null);
    if (!incidentLayerEnabled) setMapFocus(undefined);
    setIncidentLayerEnabled(!incidentLayerEnabled);
  }

  function selectFestival(festival: LocatedFestival) {
    if (festival.festival_id === selectedFestivalId) {
      setFestivalMenuOpen(false);
      return;
    }
    setPicked(festival);
    setSelectedId(festival.festival_id);
    setFacilities([]);
    setFacilitiesLoading(true);
    setCrowd(null);
    setCrowdLoading(true);
    setRoadCrowdMap(null);
    if (festival.festival_id !== selectedFestivalId) {
      setIncidents(null);
      setSelectedIncidentId(null);
    }
    setCrowdOpen(false);
    setSelectedCrowdZoneName(null);
    setFestivalMenuOpen(false);
    setFestivalMarkerSelected(false);
    setSelectedFacilityId(null);
    setSelectedClusterId(null);
    setMapFocus(undefined);
    setVisibleFacilityCount(FACILITY_LIST_PAGE_SIZE);
  }

  function selectFacilityGroup(group: FacilityGroup) {
    setFacilityCategory("all");
    if (group === facilityGroup) return;
    setFacilityGroup(group);
    setFacilities([]);
    setFacilitiesLoading(true);
    setSelectedFacilityId(null);
    setSelectedClusterId(null);
    setVisibleFacilityCount(FACILITY_LIST_PAGE_SIZE);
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
      listPickerFestivals({ q: trimmedQuery }, controller.signal, true)
        .then((result) => {
          if (controller.signal.aborted) return;
          const located = result.filter(hasLocation);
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
  }, [trimmedQuery]);

  const groupOptions: Array<{
    key: FacilityGroup;
    label: string;
    Icon: typeof TrainFront;
  }> = [
    { key: "transport", label: "교통", Icon: TrainFront },
    { key: "food", label: "숙소·관광", Icon: BedDouble },
    { key: "safety", label: "편의·안전", Icon: ShieldCheck },
  ];

  const visibleFacilities = useMemo(
    () =>
      facilityCategory === "all"
        ? facilities
        : facilities.filter((facility) => facility.category === facilityCategory),
    [facilities, facilityCategory],
  );
  const orderedVisibleFacilities = useMemo(
    () => [...visibleFacilities].sort((left, right) => left.distance_m - right.distance_m),
    [visibleFacilities],
  );
  const listedFacilities = orderedVisibleFacilities.slice(0, visibleFacilityCount);
  const facilityStatuses = (facilityCategory === "all" ? FACILITY_GROUPS[facilityGroup] : [facilityCategory])
    .map((category) => getFacilityStatus(facilitiesResult, category));
  const facilitiesUnavailable = facilityStatuses.includes("unavailable");
  const facilitiesUnsupported = facilityStatuses.every((status) => status === "unsupported");
  const facilitiesUnverified = facilityStatuses.some(
    (status) => status === "unverified" || status === "unsupported",
  );
  const failedCategories = Object.values(facilitiesResult?.categories_status ?? {})
    .filter((status) => status === "unavailable").length;
  const facilityError = facilityCategory === "all" || failedCategories <= 1
    ? facilitiesResult?.error?.message
    : undefined;
  const facilityNotice = facilitiesUnavailable
    ? facilityError || "지금은 일부 주변 시설 정보를 불러올 수 없어요."
    : facilitiesUnverified ? "아직 일부 주변 시설 정보를 확인하지 못했어요." : null;
  const remainingFacilityCount = Math.max(
    0,
    orderedVisibleFacilities.length - visibleFacilityCount,
  );
  // 렌더마다 새 배열을 넘기면 지도가 매번 다시 그려지므로 묶어 둔다.
  const mapMarkers = useMemo<KakaoMapMarker[]>(() => {
    const facilitiesByMarkerId = new Map(
      visibleFacilities.map((facility) => [`facility:${facility.facility_id}`, facility]),
    );
    const buildingKey = (address?: string | null) =>
      (address ?? "").normalize("NFKC").toLocaleLowerCase("ko-KR").replace(/[^0-9a-z가-힣]/g, "");
    const facilityMarkers: KakaoMapMarker[] = visibleFacilities.map((facility) => ({
      id: `facility:${facility.facility_id}`,
      lat: facility.lat,
      lng: facility.lng,
      title: `${facility.name} · ${FACILITY_LABELS[facility.category]}`,
      label: FACILITY_SYMBOLS[facility.category],
      centered: facility.category === "bus_stop",
      icon:
        facility.category === "subway_station"
          ? "subway" as const
          : facility.category === "toilet"
            ? "toilet" as const
            : undefined,
      variant: facilityGroup,
      selected: selectedFacilityId === facility.facility_id,
    }));
    const clustered: KakaoMapMarker[] = [];
    const focusedFacilityMarker = facilityMarkers.find((marker) => marker.selected);
    const remaining = focusedFacilityMarker ? [focusedFacilityMarker] : [...facilityMarkers];
    while (remaining.length) {
      const first = remaining.shift()!;
      const members = [first];
      for (let index = remaining.length - 1; index >= 0; index -= 1) {
        const candidate = remaining[index];
        const firstFacility = first.id ? facilitiesByMarkerId.get(first.id) : undefined;
        const candidateFacility = candidate.id ? facilitiesByMarkerId.get(candidate.id) : undefined;
        const firstAddress = buildingKey(firstFacility?.address);
        const candidateAddress = buildingKey(candidateFacility?.address);
        const sameBuilding = Boolean(firstAddress) && firstAddress === candidateAddress;
        const latMeters = (candidate.lat - first.lat) * 111_320;
        const lngMeters = (candidate.lng - first.lng) * 88_000;
        if (sameBuilding || Math.hypot(latMeters, lngMeters) <= 28) {
          members.push(candidate);
          remaining.splice(index, 1);
        }
      }
      if (members.length === 1) {
        clustered.push(first);
        continue;
      }
      members.sort((left, right) => (left.title ?? "").localeCompare(right.title ?? "", "ko"));
      const clusterId = `cluster:${members.map((member) => member.id).join("|")}`;
      clustered.push({
        id: clusterId,
        lat: members.reduce((sum, member) => sum + member.lat, 0) / members.length,
        lng: members.reduce((sum, member) => sum + member.lng, 0) / members.length,
        title: `주변 장소 ${members.length}곳`,
        label: String(members.length),
        centered: true,
        variant: facilityGroup,
        selected: selectedClusterId === clusterId,
        clusterMembers: members,
      });
    }
    return [
      ...(selected
        ? [{
            id: `festival:${selected.festival_id}`,
            lat: selected.lat,
            lng: selected.lng,
            title: `${selected.name} 축제장`,
            label: "🎪",
            icon: "festival" as const,
            variant: "festival" as const,
            selected: festivalMarkerSelected,
          }]
        : []),
      ...clustered,
    ];
  }, [facilityGroup, festivalMarkerSelected, selected, selectedClusterId, selectedFacilityId, visibleFacilities]);

  const handleMarkerClick = useCallback((marker: KakaoMapMarker) => {
    if (marker.id === "companion-meeting") { setShowMeetingPlace(true); return; }
    setShowMeetingPlace(false);
    if (marker.id?.startsWith("incident:")) {
      setSelectedIncidentId(marker.id);
      incidentPanelRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      return;
    }
    if (marker.id?.startsWith("cluster:")) {
      setFestivalMarkerSelected(false);
      setSelectedFacilityId(null);
      setSelectedClusterId((current) => current === marker.id ? null : marker.id!);
      return;
    }
    if (marker.id?.startsWith("facility:")) {
      const facilityId = marker.id.slice("facility:".length);
      const index = orderedVisibleFacilities.findIndex((facility) => facility.facility_id === facilityId);
      if (index === -1) return;
      setFestivalMarkerSelected(false);
      setSelectedClusterId(null);
      setSelectedFacilityId(facilityId);
      const requiredCount = Math.ceil((index + 1) / FACILITY_LIST_PAGE_SIZE) * FACILITY_LIST_PAGE_SIZE;
      setVisibleFacilityCount((count) => Math.max(count, requiredCount));
      window.requestAnimationFrame(() => {
        selectedFacilityRowRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      });
      return;
    }
    if (marker.id?.startsWith("festival:")) {
      setFestivalMarkerSelected(true);
      setSelectedFacilityId(null);
      setSelectedClusterId(null);
      window.requestAnimationFrame(() => {
        festivalInfoRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
      });
    }
  }, [orderedVisibleFacilities]);
  const selectedFacility = visibleFacilities.find(
    (facility) => facility.facility_id === selectedFacilityId,
  );
  const selectedFacilityExtras = selectedFacility?.extra
    ? Object.entries(selectedFacility.extra)
        .filter(([key, value]) => FACILITY_EXTRA_LABELS[key] && value != null && value !== "")
        .map(([key, value]) => ({ label: FACILITY_EXTRA_LABELS[key], value: String(value) }))
    : [];

  const selectedFacilityDetails = selectedFacility ? (
    <article
      aria-label={`${selectedFacility.name} 상세 정보`}
      className="mt-3 rounded-card-lg border border-brand/35 bg-brand-soft/35 p-4 shadow-sm"
    >
      <div className="flex items-start gap-3">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-card bg-surface text-lg font-black text-brand shadow-sm" aria-hidden="true">
          {FACILITY_SYMBOLS[selectedFacility.category]}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-black text-ink">{selectedFacility.name}</h3>
            <span className="rounded-chip bg-brand px-2 py-1 text-[10px] font-extrabold text-surface">
              {FACILITY_LABELS[selectedFacility.category]}
            </span>
          </div>
          <p className="mt-1 text-[11px] font-semibold text-muted">선택한 지도 위치의 상세 정보예요.</p>
        </div>
      </div>

      <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2">
        <div className="rounded-card bg-surface px-3 py-2.5">
          <dt className="font-bold text-muted">주소</dt>
          <dd className="mt-1 font-semibold leading-relaxed text-ink">
            {selectedFacility.address || "주소 정보가 제공되지 않았어요."}
          </dd>
        </div>
        <div className="rounded-card bg-surface px-3 py-2.5">
          <dt className="font-bold text-muted">축제장에서</dt>
          <dd className="mt-1 font-semibold text-ink">
            {formatDistance(selectedFacility.distance_m)} · 도보 약 {estimateWalkingMinutes(selectedFacility.distance_m)}분
          </dd>
        </div>
        {selectedFacilityExtras.map((item) => (
          <div key={`${item.label}-${item.value}`} className="rounded-card bg-surface px-3 py-2.5">
            <dt className="font-bold text-muted">{item.label}</dt>
            <dd className="mt-1 font-semibold text-ink">{item.value}</dd>
          </div>
        ))}
        {selectedFacility.category === "bus_stop" && selectedFacility.ref_code ? (
          <div className="rounded-card bg-surface px-3 py-2.5">
            <dt className="font-bold text-muted">정류소 번호 (ARS)</dt>
            <dd className="mt-1 font-semibold text-ink">{selectedFacility.ref_code}</dd>
          </div>
        ) : null}
        {getFacilitySourceLabel(selectedFacility.source) ? (
          <div className="rounded-card bg-surface px-3 py-2.5">
            <dt className="font-bold text-muted">정보 출처</dt>
            <dd className="mt-1 font-semibold text-ink">{getFacilitySourceLabel(selectedFacility.source)}</dd>
          </div>
        ) : null}
      </dl>
    </article>
  ) : null;

  const crowdColorClass: Record<AvailableMapCrowd["color"], string> = {
    green: "bg-crowd-green text-ink",
    yellow: "bg-crowd-yellow text-ink",
    orange: "bg-crowd-orange text-ink",
    red: "bg-crowd-red text-ink",
  };
  const crowdZones = useMemo(() => {
    if (!crowd?.available) return [];
    return crowd.zones.map((zone) => {
      const paths = zone.boundary.filter((ring) => ring.length >= 3);
      return { ...zone, paths, center: zone.center ?? getPathCenter(paths) };
    });
  }, [crowd]);
  const selectedCrowdZone = crowdZones.find((zone) => zone.areaName === selectedCrowdZoneName);
  const visibleCrowdZones = selectedCrowdZone ? [selectedCrowdZone] : crowdZones;
  const zonesWithBoundaries = visibleCrowdZones.filter((zone) => zone.paths.length > 0);
  const crowdMapAreas: KakaoMapArea[] = crowdLayerEnabled
    ? zonesWithBoundaries.map((zone) => ({
        id: `crowd-${zone.areaName}`,
        label: `${zone.areaName} · 혼잡도 ${zone.level}`,
        paths: zone.paths,
        fillColor: CROWD_MAP_COLOR[zone.color],
        strokeColor: CROWD_MAP_COLOR[zone.color],
        fillOpacity: selectedCrowdZone ? 0.26 : 0.18,
        strokeOpacity: selectedCrowdZone ? 1 : 0.85,
        strokeWeight: selectedCrowdZone ? 3 : 2,
      }))
    : [];
  const roadResponse = roadCrowdMap === "error" ? null : roadCrowdMap;
  const oldCrowdAreas: KakaoMapArea[] = crowdPolygons(roadResponse).map((polygon) => ({
    id: `population-${polygon.areaCode}`, label: `${polygon.name} 혼잡도 ${polygon.level}`,
    paths: polygon.rings.map((ring) => ring.map(([lat, lng]) => ({ lat, lng }))),
    fillColor: polygon.level === "붐빔" ? MAP_PALETTE.areaRed : polygon.level === "약간 붐빔" ? MAP_PALETTE.areaOrange : polygon.level === "보통" ? MAP_PALETTE.areaYellow : MAP_PALETTE.areaGreen,
    strokeColor: MAP_PALETTE.white, fillOpacity: 0.32, strokeOpacity: 0.8, strokeWeight: 1,
  }));
  const overlayAreas = selectedCrowdZone ? crowdMapAreas : [...crowdMapAreas, ...oldCrowdAreas];
  const mapCrowdStatus = selectedCrowdZone ?? (crowd?.available ? crowd : null);
  const roadStyledLines: KakaoMapStyledPolyline[] = roadLines(roadResponse).map((road) => ({
    id: road.linkId, path: road.path,
    strokeColor: road.level === "정체" ? MAP_PALETTE.areaRed : road.level === "서행" ? MAP_PALETTE.roadAmber : MAP_PALETTE.roadGreen,
    strokeWeight: road.level === "정체" ? 5 : road.level === "서행" ? 4 : 3, strokeOpacity: 0.95,
  }));
  const incidentResponse = incidents === "error" ? null : incidents;
  const incidentEntries = activeTrafficIncidents(incidentResponse).map((item, index) => ({
    item,
    id: `incident:${index}`,
  }));
  const selectedIncident = incidentEntries.find(({ id }) => id === selectedIncidentId)?.item;
  const incidentMarkers: KakaoMapMarker[] = incidentEntries.map(({ item, id }) => ({
    id,
    lat: item.lat,
    lng: item.lng,
    title: `${INCIDENT_LABELS[item.type]} · ${item.title}`,
    label: "⚠",
    variant: "incident",
    selected: id === selectedIncidentId,
  }));
  const showIncidentMarkers = incidentLayerEnabled && incidentMarkers.length > 0;
  const meetingPoint = showMeetingPlace ? initialMeetingPlace : null;
  const allMapMarkers: KakaoMapMarker[] = [
    ...mapMarkers,
    ...(showIncidentMarkers ? incidentMarkers : []),
    ...(initialMeetingPlace ? [{ ...initialMeetingPlace, id: "companion-meeting", title: initialMeetingPlace.name,
      label: "만남", caption: initialMeetingPlace.name, variant: "safety" as const, selected: showMeetingPlace }] : []),
  ];
  let incidentMessage = "";
  if (incidents === null) {
    incidentMessage = "주변 교통 돌발상황을 확인하고 있어요.";
  } else if (incidents === "error") {
    incidentMessage = "돌발상황을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.";
  } else if (incidents.is_mock) {
    incidentMessage = "현재 실시간 돌발상황 정보가 연결되지 않았어요.";
  } else if (incidents.status === "stale") {
    incidentMessage = "최근 돌발상황 정보를 확인할 수 없어요.";
  } else if (incidents.status !== "ok") {
    incidentMessage = "이 지역의 돌발상황 정보를 확인할 수 없어요.";
  } else if (incidentEntries.length === 0) {
    incidentMessage = "축제장 주변 2 km 이내에 현재 확인된 돌발상황이 없어요.";
  }
  let roadMessage: string;
  if (roadCrowdMap === null) {
    roadMessage = "도로 소통 정보를 확인하고 있어요.";
  } else if (roadCrowdMap === "error") {
    roadMessage = "도로 소통 정보를 불러오지 못했어요.";
  } else {
    const status = roadResponse?.layers.road_traffic?.status;
    if (roadResponse?.layers.road_traffic?.reason === "viewport_too_wide") roadMessage = "도로 소통 정보를 보려면 지도를 확대해 주세요.";
    else if (roadResponse?.layers.road_traffic?.reason === "viewport_no_coverage") roadMessage = "현재 지도 범위에 도로 관측 구역이 없어요.";
    else if (status === "stale") roadMessage = "최근 도로 소통 정보를 확인할 수 없어요.";
    else if (status !== "ok") roadMessage = "이 지역의 도로 소통 정보를 확인할 수 없어요.";
    else if (roadStyledLines.length === 0) roadMessage = "표시할 도로 구간이 없어요.";
    else roadMessage = `도로 소통 ${roadStyledLines.length}개 구간 표시 중`;
  }
  const crowdLabel = crowd?.available ? crowd.level : crowd?.reason ?? "정보 없음";

  const facilitySectionTitle: Record<FacilityGroup, string> = {
    transport: "주변 교통",
    food: "주변 숙소·관광",
    safety: "주변 편의·안전시설",
  };

  return (
    <div className="space-y-4 px-4 pb-4 pt-3">
      {initialMeetingPlace ? (
        <section aria-label="동행 만남 장소" className="rounded-card border border-brand/20 bg-brand-soft p-4">
          <p className="text-xs font-bold text-brand">동행 만남 장소</p>
          <h1 className="mt-1 font-bold">{initialMeetingPlace.name}</h1>
          <p className="mt-1 text-sm text-muted">{initialMeetingPlace.address}</p>
          <button type="button" className="mt-2 text-sm font-semibold text-brand underline"
            onClick={() => setShowMeetingPlace((value) => !value)}>
            {showMeetingPlace ? "축제 중심으로 보기" : "만남 장소 중심으로 보기"}
          </button>
        </section>
      ) : null}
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
                  <span className="block text-[10px] text-brand">{festivalPickerState(festival).label} · {formatFestivalPeriod(festival.start_date, festival.end_date)}</span>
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
            <button
              type="button"
              aria-expanded={crowdOpen}
              aria-label={`현재 혼잡도 ${crowdLabel}`}
              onClick={() => setCrowdOpen((open) => !open)}
              className="flex min-w-[104px] items-center justify-center gap-1.5 rounded-input border border-brand/20 bg-surface px-2.5 shadow-card"
            >
              <Users className="h-4 w-4 shrink-0 text-brand" aria-hidden="true" />
              <span className="text-[10px] font-bold text-ink">현재 혼잡도</span>
              <span
                className={`rounded-chip px-2 py-1 text-[10px] font-extrabold ${
                  crowd?.available ? crowdColorClass[crowd.color] : "bg-surface-muted text-muted"
                }`}
              >
                {crowdLoading ? "확인 중" : crowdLabel}
              </span>
            </button>

            {festivalMenuOpen ? (
              <div className="absolute left-0 right-0 top-[calc(100%+8px)] z-30 max-h-64 overflow-y-auto rounded-card-lg border border-line-light bg-surface p-2 shadow-xl">
                <p className="px-3 py-1 text-[10px] text-muted">진행 중인 축제 → 개최 예정 → 장기 행사 순 · 장기는 180일 이상</p>
                {festivals.map((festival) => (
                  <button
                    key={festival.festival_id}
                    type="button"
                    onClick={() => selectFestival(festival)}
                    className="flex w-full items-center justify-between gap-2 rounded-card px-3 py-2.5 text-left hover:bg-surface-muted"
                  >
                    <span className="min-w-0">
                      <strong className="block truncate text-xs font-extrabold text-ink">{festival.name}</strong>
                      <span className="block text-[10px] text-brand">{festivalPickerState(festival).label} · {formatFestivalPeriod(festival.start_date, festival.end_date)}</span>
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

          {crowdOpen ? (
            <section
              aria-label="혼잡도 상세"
              className="rounded-card border border-line-light bg-surface-soft/70 px-4 py-3 shadow-sm"
            >
              {crowdLoading ? (
                <p className="text-xs font-semibold text-muted">혼잡 정보를 확인하고 있어요.</p>
              ) : crowd?.available ? (
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-3">
                    <strong className="truncate text-sm font-extrabold text-ink">{crowd.areaName}</strong>
                    <span className={`shrink-0 rounded-chip px-2.5 py-1 text-[11px] font-extrabold ${crowdColorClass[crowd.color]}`}>
                      {crowd.level}
                    </span>
                  </div>
                  {crowd.message ? <p className="text-xs leading-relaxed text-ink">{crowd.message}</p> : null}
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-[10px] font-medium text-muted">
                    {crowd.populationMin != null && crowd.populationMax != null ? (
                      <span>예상 인구 {crowd.populationMin.toLocaleString()}~{crowd.populationMax.toLocaleString()}명</span>
                    ) : null}
                    {crowd.observedAt ? <span>서울시 관측 {formatDateTimeShort(crowd.observedAt)}</span> : null}
                    {crowd.isEstimate ? <span>추정 정보</span> : null}
                    {crowd.stale ? <span className="font-bold text-brand">업데이트 지연</span> : null}
                    <button type="button" onClick={() => setCrowdAttempt((value) => value + 1)}
                      className="inline-flex items-center gap-1 font-bold text-brand">
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />다시 확인
                    </button>
                  </div>
                  <p className="text-[10px] text-muted">5분마다 자동 확인합니다. 서울시 원본 갱신이 지연되면 관측 시각은 그대로일 수 있어요.</p>
                  {crowdZones.length > 1 ? (
                    <div role="group" aria-label="주변 혼잡 구역" className="grid gap-1.5 pt-1 sm:grid-cols-2">
                      {crowdZones.map((zone) => {
                        const active = zone === selectedCrowdZone;
                        return (
                          <button
                            key={zone.areaName}
                            type="button"
                            aria-pressed={active}
                            onClick={() => {
                              setSelectedCrowdZoneName(active ? null : zone.areaName);
                              setCrowdLayerEnabled(true);
                              const center = active ? selected : zone.center;
                              setMapFocus(center ? { lat: center.lat, lng: center.lng } : undefined);
                            }}
                            className={`flex min-h-9 items-center justify-between gap-2 rounded-card border px-3 py-2 text-left transition-colors ${
                              active
                                ? "border-brand bg-brand-soft"
                                : "border-transparent bg-surface hover:border-brand/40"
                            }`}
                          >
                            <span className="min-w-0">
                              <span className="block truncate text-[11px] font-bold text-ink">{zone.areaName}</span>
                              {zone.paths.length === 0 ? <span className="block text-[10px] text-muted">경계 정보 없음</span> : null}
                            </span>
                            <span className={`shrink-0 rounded-chip px-2 py-0.5 text-[9px] font-extrabold ${crowdColorClass[zone.color]}`}>
                              {zone.level}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              ) : crowd ? (
                <div className="flex items-center justify-between gap-3">
                  <div className="space-y-1">
                    <p className="text-xs font-extrabold text-ink">{crowd.reason}</p>
                    <p className="text-xs font-semibold leading-relaxed text-muted">
                      {crowd.message || "이 축제 주변의 실시간 혼잡 정보를 제공하지 않아요."}
                    </p>
                  </div>
                  {crowd.reason === "조회 지연" ? (
                    <button
                      type="button"
                      onClick={() => setCrowdAttempt((value) => value + 1)}
                      className="inline-flex shrink-0 items-center gap-1 rounded-chip border border-line-light bg-surface px-3 py-1.5 text-[10px] font-extrabold text-ink"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      다시 확인
                    </button>
                  ) : null}
                </div>
              ) : (
                <p className="text-xs font-semibold text-muted">이 축제 주변의 혼잡 정보를 확인하지 못했어요.</p>
              )}
            </section>
          ) : null}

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
                  setVisibleFacilityCount(FACILITY_LIST_PAGE_SIZE);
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
            {kakaoKey ? (
              <KakaoMap
                center={meetingPoint ?? selected}
                focusPoint={meetingPoint ?? mapFocus}
                markers={allMapMarkers}
                areas={overlayAreas}
                styledPolylines={roadLayerEnabled ? roadStyledLines : []}
                onMarkerClick={handleMarkerClick}
                onViewportChange={handleViewportChange}
                level={4}
                fitBounds={!meetingPoint && showIncidentMarkers}
                className="h-[420px] w-full sm:h-[480px]"
              />
            ) : (
              <OpenStreetMap
                center={meetingPoint ?? selected}
                focusPoint={meetingPoint ?? mapFocus}
                title={meetingPoint?.name ?? selectedFacility?.name ?? selected.name}
                initialZoom={showIncidentMarkers ? 13 : 14}
                markers={allMapMarkers.map((marker) => ({
                  ...marker,
                  title: marker.title ?? "지도 위치",
                  label: marker.label ?? "●",
                }))}
                areas={overlayAreas}
                styledPolylines={roadLayerEnabled ? roadStyledLines : []}
                onMarkerClick={handleMarkerClick}
                onViewportChange={handleViewportChange}
                className="h-[420px] w-full sm:h-[480px]"
              />
            )}
            <div className="absolute right-3 top-3 z-10 flex flex-wrap justify-end gap-1.5" role="group" aria-label="혼잡 지도 레이어">
              {([
                ["인파", crowdLayerEnabled, () => setCrowdLayerEnabled((value) => !value)],
                ["도로", roadLayerEnabled, () => {
                  setRoadCrowdMap(null);
                  setRoadLayerEnabled((value) => !value);
                }],
                ["돌발", incidentLayerEnabled, toggleIncidentLayer],
              ] as const).map(([label, active, toggle]) => (
                <button key={label} type="button" aria-pressed={active} onClick={toggle}
                  className={`rounded-chip px-2.5 py-1.5 text-[10px] font-extrabold shadow-card ${active ? "bg-brand text-white" : "bg-surface/95 text-ink"}`}>
                  {label}
                </button>
              ))}
            </div>
            {roadLayerEnabled || incidentLayerEnabled ? (
              <div role="status" className="absolute right-3 top-12 z-10 max-w-60 space-y-1 rounded-card bg-surface/95 px-3 py-2 text-xs leading-4 text-ink shadow-card">
                {roadLayerEnabled ? <p>{roadMessage}</p> : null}
                {incidentLayerEnabled ? (
                  <p>{incidentMessage || `돌발상황 ${incidentEntries.length}건 표시 중`}</p>
                ) : null}
              </div>
            ) : null}
            <span className="absolute left-3 top-3 z-10 rounded-chip bg-surface/95 px-3 py-1.5 text-[11px] font-extrabold text-ink shadow-card backdrop-blur-sm">
              {facilitiesLoading
                ? "주변 시설 확인 중"
                : `${FACILITY_LABELS[FACILITY_GROUPS[facilityGroup][0]]} 등 ${facilities.length}곳`}
            </span>
            {crowdLoading ? (
              <span className="absolute bottom-3 right-3 z-10 inline-flex items-center gap-2 rounded-chip bg-surface/95 px-3 py-1.5 text-[11px] font-extrabold text-muted shadow-card backdrop-blur-sm">
                <span className="h-3 w-3 animate-pulse rounded-full bg-line-light" aria-hidden="true" />
                혼잡도 확인 중
              </span>
            ) : mapCrowdStatus ? (
              <span className="absolute bottom-3 right-3 z-10 inline-flex items-center gap-2 rounded-chip bg-surface/95 px-3 py-1.5 text-[11px] font-extrabold text-ink shadow-card backdrop-blur-sm">
                <span className={`h-3 w-3 rounded-full ${crowdColorClass[mapCrowdStatus.color].split(" ")[0]}`} aria-hidden="true" />
                <span>
                  {selectedCrowdZone ? `${selectedCrowdZone.areaName} · ` : ""}혼잡도 {mapCrowdStatus.level}
                  {zonesWithBoundaries.length === 0 ? <span className="block text-[10px] text-muted">경계 정보 없음</span> : null}
                </span>
              </span>
            ) : crowd && !crowd.available ? (
              <button
                type="button"
                onClick={() => setCrowdOpen(true)}
                className="absolute bottom-3 right-3 z-10 inline-flex items-center gap-2 rounded-chip bg-surface/95 px-3 py-1.5 text-[11px] font-extrabold text-muted shadow-card backdrop-blur-sm"
              >
                혼잡도 {crowd.reason}
              </button>
            ) : null}
          </section>

          <div
            aria-label="지도 마커 범례"
            className="no-scrollbar flex items-center gap-2 overflow-x-auto rounded-card border border-line-light bg-surface px-3 py-2 text-[10px] font-bold text-ink shadow-sm"
          >
            <span className="flex shrink-0 items-center gap-1.5">
              <span className="h-3 w-3 rounded-full bg-brand" aria-hidden="true" /> 축제장
            </span>
            {crowd?.available ? (
              <span className="mx-1 h-4 w-px shrink-0 bg-line-light" aria-hidden="true" />
            ) : null}
            {crowd?.available
              ? CROWD_LEGEND.map((item) => (
                  <span key={item.label} className="flex shrink-0 items-center gap-1">
                    <span className={`h-2.5 w-2.5 rounded-full ${item.className}`} aria-hidden="true" />
                    {item.label}
                  </span>
                ))
              : null}
            {Array.from(new Set(visibleFacilities.map((facility) => facility.category))).map((category) => (
              <span key={category} className="flex shrink-0 items-center gap-1">
                <span aria-hidden="true">{FACILITY_SYMBOLS[category]}</span>
                {FACILITY_LABELS[category]}
              </span>
            ))}
          </div>

          {incidentLayerEnabled ? (
            <section
              ref={incidentPanelRef}
              aria-labelledby="map-incident-heading"
              className="scroll-mt-24 rounded-card-lg border border-line-light bg-surface p-4 shadow-sm"
            >
              <h2 id="map-incident-heading" className="text-base font-black text-ink">
                주변 돌발상황{incidentEntries.length > 0 ? ` (${incidentEntries.length}건)` : ""}
              </h2>
              {selectedIncident ? (
                <article aria-label="돌발상황 상세" className="mt-3 rounded-card border border-brand/35 bg-brand-soft/35 p-3">
                  <p className="text-sm font-bold text-ink">
                    {INCIDENT_LABELS[selectedIncident.type]} · {selectedIncident.title}
                  </p>
                  <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                    <div className="flex gap-1.5">
                      <dt className="font-bold">시작</dt>
                      <dd>{formatDateTimeShort(selectedIncident.start_at)}</dd>
                    </div>
                    {selectedIncident.end_at ? (
                      <div className="flex gap-1.5">
                        <dt className="font-bold">종료</dt>
                        <dd>{formatDateTimeShort(selectedIncident.end_at)}</dd>
                      </div>
                    ) : null}
                    <div className="flex gap-1.5">
                      <dt className="font-bold">출처</dt>
                      <dd>{INCIDENT_SOURCES[selectedIncident.source]}</dd>
                    </div>
                  </dl>
                </article>
              ) : null}
              {incidentEntries.length > 0 ? (
                <ul className="mt-3 grid gap-2 sm:grid-cols-2">
                  {incidentEntries.map(({ item, id }) => (
                    <li key={id}>
                      <button
                        type="button"
                        aria-pressed={id === selectedIncidentId}
                        onClick={() => {
                          setSelectedIncidentId(id);
                          setMapFocus({ lat: item.lat, lng: item.lng });
                        }}
                        className="flex w-full items-center gap-2 rounded-card border border-line-light px-3 py-2 text-left text-sm text-ink aria-pressed:border-brand aria-pressed:bg-brand-soft"
                      >
                        <span className="shrink-0 font-bold">{INCIDENT_LABELS[item.type]}</span>
                        <span className="grow">{item.title}</span>
                        <span className="shrink-0 text-xs text-muted">{formatDistance(item.distance_m)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}

          {festivalMarkerSelected ? (
            <section
              ref={festivalInfoRef}
              aria-label={`${selected.name} 축제 정보`}
              className="scroll-mt-24 rounded-card-lg border border-brand/35 bg-brand-soft/35 p-4 shadow-sm"
            >
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-chip bg-brand px-2.5 py-1 text-[10px] font-extrabold text-surface">
                      축제장
                    </span>
                    <h2 className="truncate text-lg font-black text-ink">{selected.name}</h2>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs font-semibold text-muted">
                    <span className="inline-flex items-center gap-1.5">
                      <CalendarDays className="h-3.5 w-3.5 text-brand" aria-hidden="true" />
                      {formatFestivalPeriod(selected.start_date, selected.end_date)}
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                      <MapPin className="h-3.5 w-3.5 text-brand" aria-hidden="true" />
                      {getRegionLabel(selected.region_code)} · {selected.venue_name ?? "장소 미정"}
                    </span>
                  </div>
                </div>
                <Link
                  href={`/festivals/${encodeURIComponent(selected.festival_id)}`}
                  className="inline-flex shrink-0 items-center justify-center gap-1 rounded-chip bg-brand px-4 py-2.5 text-xs font-extrabold text-surface shadow-sm"
                >
                  축제 상세보기
                  <ChevronRight className="h-4 w-4" aria-hidden="true" />
                </Link>
              </div>
            </section>
          ) : null}

          <section aria-label="주변 시설 목록" className="-mx-4 rounded-t-[28px] border-t border-line-light bg-surface px-4 pb-2 pt-3 shadow-[0_-8px_24px_rgba(52,53,54,0.08)]">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <span className="h-6 w-1.5 shrink-0 rounded-chip bg-brand" aria-hidden="true" />
                <h2 className="truncate text-lg font-black text-ink">{facilitySectionTitle[facilityGroup]}</h2>
                <span className="shrink-0 text-xs font-semibold text-muted">
                  ({facilitiesLoading || (visibleFacilities.length === 0 && facilityNotice) ? "…" : `${visibleFacilities.length}곳`})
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
              <p role="status" className="py-10 text-center text-xs font-semibold text-muted">
                {facilitiesUnavailable ? facilityError || "지금은 주변 시설 정보를 불러올 수 없어요."
                  : facilitiesUnsupported ? "선택한 종류의 주변 시설은 지원하지 않아요."
                    : facilitiesUnverified ? "아직 주변 시설 정보를 확인하지 못했어요."
                    : "선택한 종류의 주변 시설 정보가 없어요."}
              </p>
            ) : (
              <>
                {facilityNotice ? <p role="status" className="mt-2 text-xs text-muted">{facilityNotice}</p> : null}
                <ul className="mt-3 space-y-2">
                  {listedFacilities.map((facility) => (
                    <li
                      key={facility.facility_id}
                      ref={selectedFacilityId === facility.facility_id ? selectedFacilityRowRef : undefined}
                      className="scroll-mt-24"
                    >
                      <button
                        type="button"
                        aria-label={`${facility.name} 지도에서 보기`}
                        aria-expanded={selectedFacilityId === facility.facility_id}
                        onClick={() => {
                          setFestivalMarkerSelected(false);
                          if (selectedFacilityId === facility.facility_id) {
                            setSelectedFacilityId(null);
                            return;
                          }
                          setSelectedFacilityId(facility.facility_id);
                          setMapFocus({ lat: facility.lat, lng: facility.lng });
                        }}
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
                        {selectedFacilityId === facility.facility_id ? (
                          <span className="shrink-0 rounded-chip bg-brand px-2 py-1 text-[10px] font-extrabold text-surface">선택한 위치</span>
                        ) : null}
                        {selectedFacilityId === facility.facility_id ? (
                          <ChevronDown className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                        ) : (
                          <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                        )}
                      </button>
                      {selectedFacilityId === facility.facility_id ? selectedFacilityDetails : null}
                    </li>
                  ))}
                </ul>
                {remainingFacilityCount > 0 ? (
                  <button
                    type="button"
                    aria-label={`주변 시설 ${Math.min(FACILITY_LIST_PAGE_SIZE, remainingFacilityCount)}개 더보기`}
                    onClick={() =>
                      setVisibleFacilityCount((count) => count + FACILITY_LIST_PAGE_SIZE)
                    }
                    className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-card border border-brand/25 bg-brand-soft/35 py-3 text-xs font-extrabold text-brand transition hover:border-brand/45 hover:bg-brand-soft/60"
                  >
                    <Plus className="h-4 w-4" aria-hidden="true" />
                    더보기
                    <span className="font-semibold text-muted">
                      ({remainingFacilityCount}개 남음)
                    </span>
                  </button>
                ) : null}
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}
