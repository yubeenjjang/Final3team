import { readAssistantRouteLabels, withAssistantRouteLabels } from "./assistantRouteLabels";
import { RouteQueryTime } from "./RouteQueryTime";
import { SubwayProfile } from "./SubwayProfile";
import { useCallback, useEffect, useState } from "react";
import { Accessibility, ArrowLeftRight, BusFront, CarFront, ChevronDown, Clock, Crown, Footprints, MapPinOff, MapPinned, Route, Sparkles, TrainFront, UsersRound, Zap } from "lucide-react";
import {
  KakaoMap,
  type KakaoMapMarker,
  type KakaoMapPoint,
  type KakaoMapStyledPolyline,
} from "@/components/KakaoMap";
import { getReturnCrowd, getReturnRoute, getSelectedReturnRoute, readRouteAccess, type CrowdObservationV2, type ElevatorStatus, type ReadyRoute, type RouteCandidate, type RouteLeg, type RoutePoint, type RouteStop } from "./api";
import { buildCrowdDecisionSummary, crowdDecisionCandidate, crowdExclusionReason, crowdUnavailableReason, recommendationForRoute } from "./routeComparisonFallback";
import { MAP_PALETTE, SUBWAY_LINE_COLORS } from "@/lib/mapPalette";
import { ApiError } from "@/lib/api/client";

import { FirstBoardingComparison } from "./FirstBoardingComparison";
import { rememberBoardingView } from "./boardingReturn";
export { FirstBoardingComparison };

const MODE_DETAILS = {
  walk: { label: "도보", Icon: Footprints },
  bus: { label: "버스", Icon: BusFront },
  subway: { label: "지하철", Icon: TrainFront },
  train: { label: "기차", Icon: TrainFront },
  car: { label: "자동차", Icon: CarFront },
  taxi: { label: "택시", Icon: CarFront },
  transit: { label: "대중교통", Icon: BusFront },
};

function subwayUnavailable(reason?: string) {
  switch (reason) {
    case "missing_verified_direction": return "승차 방향을 확인할 수 없어요.";
    case "conflicting_direction": return "노선과 정차 순서의 방향이 일치하지 않아요.";
    case "line_not_in_1_to_8": return "통계 제공 노선 밖이에요.";
    case "source_file_unavailable": return "통계 자료를 불러올 수 없어요.";
    case "source_value_missing": return "해당 시간의 통계가 없어요.";
    case "ambiguous_station_name": return "역을 하나로 특정할 수 없어요.";
    default: return "승차역과 일치하는 통계를 확인할 수 없어요.";
  }
}

function modeDetails(mode: string) {
  return MODE_DETAILS[mode as keyof typeof MODE_DETAILS] ?? { label: "이동", Icon: Route };
}

function mapPoint(lat?: number | null, lng?: number | null): KakaoMapPoint | undefined {
  return lat != null && lng != null ? { lat, lng } : undefined;
}

function endpointMarker(endpoint: ReadyRoute["origin"], prefix: string, pathPoint?: RoutePoint): KakaoMapMarker | undefined {
  const point = mapPoint(endpoint.lat, endpoint.lng) ?? mapPoint(pathPoint?.[0], pathPoint?.[1]);
  const name = endpoint.name || endpoint.label;
  return point ? { ...point, title: name ? `${prefix} · ${name}` : prefix } : undefined;
}

const TRANSIT_MODES = new Set(["bus", "subway", "train", "transit"]);

function subwayColor(line?: string | null): string {
  const normalized = line?.replace(/\s/g, "") ?? "";
  for (const line of Object.keys(SUBWAY_LINE_COLORS)) {
    if (normalized.includes(`${line}호선`)) return SUBWAY_LINE_COLORS[line]!;
  }
  return MAP_PALETTE.fallback;
}

function routeLine(leg: RouteLeg, index: number): KakaoMapStyledPolyline | undefined {
  if (!leg.path || leg.path.length < 2) return undefined;
  if (leg.mode === "walk") {
    return { id: `walk-${index}`, path: leg.path, strokeColor: MAP_PALETTE.walk, strokeWeight: 5, strokeStyle: "shortdash" };
  }
  if (leg.mode === "bus" || leg.mode === "transit") {
    return { id: `bus-${index}`, path: leg.path, strokeColor: MAP_PALETTE.bus, strokeWeight: 7 };
  }
  if (leg.mode === "subway" || leg.mode === "train") {
    return { id: `subway-${index}`, path: leg.path, strokeColor: subwayColor(leg.line), strokeWeight: 7 };
  }
  return { id: `route-${index}`, path: leg.path, strokeColor: MAP_PALETTE.route, strokeWeight: 6 };
}

function stopPoint(stop?: RouteStop, fallback?: RoutePoint): KakaoMapPoint | undefined {
  return mapPoint(stop?.lat, stop?.lng) ?? mapPoint(fallback?.[0], fallback?.[1]);
}

function routeStopMarkers(candidate?: RouteCandidate): KakaoMapMarker[] {
  if (!candidate) return [];
  const transitIndexes = candidate.legs
    .map((leg, index) => TRANSIT_MODES.has(leg.mode) ? index : -1)
    .filter((index) => index >= 0);
  const markers: KakaoMapMarker[] = [];

  transitIndexes.forEach((legIndex, transitIndex) => {
    const leg = candidate.legs[legIndex];
    const rawStops = leg.stops?.length ? leg.stops : [
      { name: leg.line ? `${leg.line} 승차` : "승차 지점" },
      { name: leg.line ? `${leg.line} 하차` : "하차 지점" },
    ];
    rawStops.forEach((stop, stopIndex) => {
      const first = stopIndex === 0;
      const last = stopIndex === rawStops.length - 1;
      if (!first && !last) return;
      const point = stopPoint(
        stop,
        first ? leg.path?.[0] : last ? leg.path?.at(-1) : undefined,
      );
      if (!point) return;

      const isFirstTransit = transitIndex === 0;
      const isLastTransit = transitIndex === transitIndexes.length - 1;
      const role = first
        ? (isFirstTransit ? "승차" : "환승 승차")
        : last
          ? (isLastTransit ? "하차" : "환승 하차")
          : "경유";
      const transfer = role.startsWith("환승");
      const subway = leg.mode === "subway" || leg.mode === "train";
      markers.push({
        ...point,
        id: `route-stop-${legIndex}-${stopIndex}`,
        title: `${role} · ${stop.name}${leg.line ? ` · ${leg.line}` : ""}`,
        caption: first || last ? `${role} · ${stop.name}` : undefined,
        icon: transfer ? "transfer" : subway ? "subway" : "bus",
        variant: transfer ? "route-transfer" : subway ? "route-subway" : "route-bus",
      });
    });
  });

  return markers;
}

function RouteMap({ route, candidate }: { route: ReadyRoute; candidate?: RouteCandidate }) {
  const paths = (candidate?.legs ?? []).flatMap((leg) => (leg.path?.length ? [leg.path] : []));
  const styledPolylines = (candidate?.legs ?? [])
    .map(routeLine)
    .filter((line): line is KakaoMapStyledPolyline => line !== undefined);
  const origin = endpointMarker(route.origin, "출발", paths[0]?.[0]);
  const destination = endpointMarker(route.destination, "도착", paths.at(-1)?.at(-1));
  const center = origin ?? destination;
  const stops = routeStopMarkers(candidate);

  return (
    <div className="relative" role="region" aria-label="길찾기 경로 지도">
      {center ? (
        <KakaoMap
          center={center}
          markers={[origin, ...stops, destination].filter((marker) => marker !== undefined)}
          styledPolylines={styledPolylines}
          className="h-[280px] w-full rounded-none border-x-0 md:h-[380px]"
        />
      ) : (
        <div className="flex h-[280px] flex-col items-center justify-center gap-2 bg-surface-soft/50 text-sm font-medium text-muted md:h-[380px]">
          <MapPinOff size={22} aria-hidden="true" /> 지도에 표시할 위치가 없어요.
        </div>
      )}
      {center ? (
        <div className="pointer-events-none absolute bottom-3 left-3 flex flex-wrap gap-1.5 rounded-xl border border-line-light bg-surface/95 px-2.5 py-2 text-[10px] font-bold text-ink shadow-md backdrop-blur-sm" aria-label="경로 지도 범례">
          <span className="inline-flex items-center gap-1"><i className="h-0 w-5 border-t-[3px] border-dashed border-slate-500" />도보</span>
          <span className="inline-flex items-center gap-1"><i className="h-[3px] w-5 rounded bg-blue-600" />버스</span>
          <span className="inline-flex items-center gap-1"><i className="h-[3px] w-5 rounded bg-violet-600" />지하철</span>
          <span className="inline-flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-full bg-orange-500" />환승</span>
        </div>
      ) : null}
    </div>
  );
}

export function RouteNotices({ notices, placement, lastServiceUnknown = false }: {
  notices?: string[];
  placement?: "summary" | "details";
  lastServiceUnknown?: boolean;
}) {
  const priority = (notices ?? []).filter((notice) => /교통통제|막차|운행이 끝|운행하지 않/.test(notice) && !/경로 \d+개는 뺐/.test(notice));
  const important = placement === "details" ? [] : [...priority];
  if (lastServiceUnknown && !important.some((notice) => /막차/.test(notice))) {
    important.push("막차 시각 확인 불가");
  }
  const details = placement === "summary" ? [] : (notices ?? []).filter((notice) =>
    !priority.includes(notice) && !/경로 \d+개는 뺐|혼잡 비교 근거|확인된 구간의 혼잡 정보를 비교|첫·끝 도보 정보가 없/.test(notice));
  if (!important.length && !details.length) return null;

  return (
    <div className="space-y-2 text-xs leading-relaxed text-muted">
      {important.length ? <ul aria-label="경로 안내" className="space-y-1 rounded-xl bg-surface-soft px-3 py-2">{important.map((notice, index) => <li key={`${notice}-${index}`}>{notice}</li>)}</ul> : null}
      {details.length ? <details className="rounded-xl border border-line-light px-3 py-2"><summary className="cursor-pointer font-bold text-ink">경로 정보 및 이용 안내</summary><ul aria-label={important.length ? "경로 이용 안내" : "경로 안내"} className="mt-2 space-y-1">{details.map((notice, index) => <li key={`${notice}-${index}`}>{notice}</li>)}</ul></details> : null}
    </div>
  );
}

function stopName(stop?: RouteStop, fallback = "이동 지점"): string {
  return stop?.name?.trim() || fallback;
}

function normalizeStationName(name?: string | null) {
  return name?.replace(/\([^)]*\)|（[^）]*）/g, "").replace(/\s/g, "").replace(/역$/, "");
}

function subwayLineNumber(line?: string | null) {
  return line?.match(/(\d+)\s*호선/)?.[1] ?? line?.trim().match(/^\d+$/)?.[0];
}

function findStopElevator(
  elevators: RouteCandidate["elevator_status"],
  stop: RouteStop | undefined,
  line: RouteLeg["line"],
  role: "board" | "alight",
) {
  const station = normalizeStationName(stop?.name);
  if (!station || !elevators?.length) return undefined;

  const stationMatches = elevators.filter((entry) => entry.status && normalizeStationName(entry.station) === station);
  const lineNumber = subwayLineNumber(line);
  const lineMatches = lineNumber
    ? stationMatches.filter((entry) => subwayLineNumber(entry.line) === lineNumber)
    : [];
  const matches = lineMatches.length ? lineMatches : stationMatches;
  return matches.find((entry) => entry.role === role)
    ?? matches.find((entry) => entry.role === "transfer")
    ?? matches[0];
}

function elevatorLabel({ status, exits, maintenance_exits: maintenanceExits }: ElevatorStatus) {
  switch (status) {
    case "available": {
      if (!exits?.length) return "엘리베이터 이용 가능";
      const otherExits = exits.length > 1 ? ` 외 ${exits.length - 1}곳` : "";
      return `엘리베이터 ${exits[0]}${otherExits}`;
    }
    case "maintenance":
      return maintenanceExits?.length
        ? `엘리베이터 점검 중(${maintenanceExits.join("·")})`
        : "엘리베이터 점검 중";
    case "none":
      return "지상 엘리베이터 없음";
    case "unknown":
      return "승강기 정보 없음";
  }
}

function StopElevatorInfo({ elevator }: { elevator?: ElevatorStatus }) {
  if (!elevator) return null;
  const needsAttention = elevator.status === "maintenance" || elevator.status === "none";
  return (
    <span className={`block text-[11px] ${needsAttention ? "font-bold text-ink" : "text-muted"}`}>
      {elevatorLabel(elevator)}
    </span>
  );
}

function accessibilityBadgeLabel(candidate: RouteCandidate) {
  switch (candidate.accessible_status) {
    case "verified":
      return "엘리베이터 정보 확인";
    case "partially_verified":
      return candidate.elevator_status?.length ? "일부 역 확인" : "승강기 확인 대상 없음";
    case "unverified":
      return "승강기 정보 미확인";
    case "blocked":
      return "점검·없음 역 포함";
  }
}

function walkEndpoints(candidate: RouteCandidate, legIndex: number, route: ReadyRoute): [string, string] {
  const previous = candidate.legs[legIndex - 1];
  const next = candidate.legs[legIndex + 1];
  const start = previous?.stops?.at(-1)?.name
    || (legIndex === 0 ? route.origin.name || route.origin.label : undefined)
    || "이전 이동 지점";
  const end = next?.stops?.[0]?.name
    || (legIndex === candidate.legs.length - 1 ? route.destination.name || route.destination.label : undefined)
    || "다음 이동 지점";
  return [start, end];
}

function hasObservation(candidate: RouteCandidate): boolean {
  const signals = candidate.crowd_evidence_v2?.signals;
  return [...(signals?.P?.areas ?? []), ...(signals?.S?.points ?? [])]
    .some((item) => item.status === "available" && Boolean(item.level));
}

const LOSS_LABELS: Record<string, string> = {
  outside_observation_areas: "관측 구역 밖", boundary: "구역 경계", overlap: "구역 중첩",
  area_not_selected: "조회 대상 제외", observation_failed: "조회 실패", api_failure: "조회 실패",
  stale_observation: "오래된 관측", invalid_observation: "관측값 없음",
  station_match_failed: "역 매칭 실패",
};

function lossText(losses?: Record<string, number>, unit = "m"): string {
  return Object.entries(losses ?? {}).filter(([, value]) => value > 0)
    .map(([reason, value]) => `${LOSS_LABELS[reason] ?? "기타 미관측"} ${value}${unit}`).join(" · ");
}

function coveragePercent(rate?: number | null): string {
  return rate != null && Number.isFinite(rate) ? `${Math.round(rate * 100)}%` : "확인 불가";
}

function NearbyIncidents({ reading }: { reading?: ReadyRoute["traffic_incidents_reference"] }) {
  const [, update] = useState(0);
  const now = Date.now();
  const expiry = reading?.valid_until ? Date.parse(reading.valid_until) : Infinity;
  const stale = reading?.status === "stale" || !(expiry > now);
  const items = reading?.status === "available" && !stale
    ? reading.items.filter(i => !i.end_at || Date.parse(i.end_at) > now) : [];
  const next = Math.min(expiry, ...items.map(i => i.end_at ? Date.parse(i.end_at) : Infinity));
  useEffect(() => {
    if (!Number.isFinite(next) || stale) return;
    const timer = window.setTimeout(() => update(n => n + 1), Math.max(0, next - Date.now()));
    return () => window.clearTimeout(timer);
  }, [next, stale]);
  const labels: Record<string, string> = { accident: "사고", control: "통제", construction: "공사", event: "행사" };
  const message = stale ? "오래된 정보라 표시하지 않아요."
    : reading?.status === "available" ? observedTime(reading.observed_at)
    : reading?.status === "timeout" ? "조회 시간 초과"
    : reading?.status === "failed" ? "조회 실패"
    : reading?.status === "unsupported" ? "비교할 도로 경로선 없음" : "관측 정보 없음";
  return <section aria-label="경로 주변 사고·공사·통제" className="space-y-1">
    <strong className="text-ink">경로 주변 사고·공사·통제</strong>
    <p>UTIC 주변 정보 · 경로 직접 영향 미확인</p>
    <p>{message}</p>
    {items.length ? <ul>{items.map((item, index) =>
      <li key={index}>{labels[item.type] ?? "돌발"} · {item.title} · 경로에서 약 {item.distance_m}m</li>)}</ul>
      : !stale && reading?.status === "available" && <p>가까운 돌발정보가 확인되지 않았어요.</p>}
  </section>;
}

function observedTime(value?: string | null): string {
  if (!value) return "관측 시각 미확인";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "관측 시각 미확인" : `${date.toLocaleString("ko-KR")} 기준`;
}

function ObservationGrades({ observations }: { observations?: CrowdObservationV2[] }) {
  const fresh = observations?.filter((item) => item.status === "available" && item.level) ?? [];
  if (!fresh.length) return <span>관측 정보 없음</span>;
  const colors: Record<string, string> = {
    "여유": "bg-crowd-green", "보통": "bg-crowd-yellow",
    "약간 붐빔": "bg-crowd-orange", "붐빔": "bg-crowd-red",
  };
  return <span className="inline-flex flex-wrap items-center gap-1">
    {[...new Set(fresh.map((item) => item.level))].map((level) => (
      <span key={level} className={`rounded-chip px-1.5 py-0.5 font-bold text-ink ${colors[level ?? ""] ?? "bg-surface-muted"}`}>{level}</span>
    ))}
    <span>{fresh.length}곳 관측</span>
  </span>;
}

function observationTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "시각 확인 불가" : new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "numeric", minute: "2-digit", hour12: true,
  }).format(parsed);
}

function observationSources(observations: CrowdObservationV2[] | undefined): string | null {
  const fresh = observations?.filter((item) => item.status === "available") ?? [];
  const sources = [...new Set(fresh.map((item) => item.source).filter(Boolean))];
  const dates = [...new Set(fresh.map((item) => item.observed_at).filter((value): value is string => Boolean(value)))];
  if (!sources.length && !dates.length) return null;
  return `출처 ${sources.map((source) => source === "seoul_citydata" ? "서울시 실시간 도시데이터" : source).join(" · ") || "미표기"} · 관측 시각 ${dates.map(observationTime).join(" · ") || "미표기"}`;
}

function CrowdEvidence({ candidate, showScore = true }: { candidate: RouteCandidate; showScore?: boolean }) {
  const evidence = candidate.crowd_evidence_v2;
  if (!evidence) return null;
  const percent = (rate?: number | null) => rate != null && Number.isFinite(rate) ? `${Math.round(rate * 100)}%` : "확인 불가";
  const observations = [...(evidence.signals?.P?.areas ?? []), ...(evidence.signals?.S?.points ?? [])];
  if (!hasObservation(candidate)) return null;
  const sourceText = observationSources(observations);
  return (
    <section aria-label="실제 관측 혼잡 정보" className="mb-4 rounded-xl border border-line-light bg-surface-soft/60 p-3 text-xs text-muted">
      <strong className="block text-sm text-ink">{showScore && Number.isFinite(evidence.score) ? `혼잡 비교 점수 ${evidence.score?.toFixed(2)}점` : "확인된 구간의 혼잡 정보"}</strong>
      {showScore ? <p className="mt-1">{Number.isFinite(evidence.score) ? "낮을수록 유리한 비교 점수예요. " : "경로 전체의 혼잡 추천 점수는 산정하지 않았어요. "}확인된 구간 기준이며 전체 경로의 혼잡도는 아니에요.</p> : null}
      {evidence.coverage_scope === "provided_walk_only" ? (
        <p className="mt-1 font-semibold text-ink">첫·끝 도보가 제공되지 않아 관측률은 제공된 도보 구간 기준이에요.</p>
      ) : null}
      <dl className="mt-2 grid gap-1">
        <div><dt className="inline font-bold text-ink">보행 구간 주변 인구 혼잡도</dt><dd className="inline"> · <ObservationGrades observations={evidence.signals?.P?.areas} /> · 제공된 도보 시간 관측 {percent(evidence.coverage?.P_time)} · 거리 관측 {percent(evidence.coverage?.P_distance)}</dd></div>
        <div><dt className="inline font-bold text-ink">지하철역 주변 인구 혼잡도</dt><dd className="inline"> · <ObservationGrades observations={evidence.signals?.S?.points} /> · 대상 역 관측 {percent(evidence.coverage?.S)}</dd></div>
      </dl>
      {sourceText ? <p className="mt-2">{sourceText}</p> : null}
      {showScore ? <p className="mt-1">관측되지 않은 구간은 평가에 포함하지 않았고, 역 주변 인구 혼잡은 객차 내부 혼잡이 아니에요.</p> : null}
    </section>
  );
}

/** 카카오 경로의 도보 거리는 첫·끝 도보를 직선 거리로 추정한 값이라 "약"을 붙인다. */
function walkLabel(walkM: number, route: ReadyRoute, scope?: RouteCandidate["walk_m_scope"]) {
  if (scope === "provided_segments_only") return `제공된 도보 ${walkM.toLocaleString("ko-KR")}m`;
  const estimated = route.provider?.toLowerCase() === "kakao";
  return `도보 ${estimated ? "약 " : ""}${walkM.toLocaleString("ko-KR")}m`;
}

function RouteDetail({ candidate, route, showCrowd, showAccessibilityDetails, onLastServiceUnknown }: {
  candidate: RouteCandidate;
  route: ReadyRoute;
  showCrowd: boolean;
  showAccessibilityDetails: boolean;
  onLastServiceUnknown: () => void;
}) {
  const [boardingCandidate, setBoardingCandidate] = useState<RouteCandidate>();
  const hasBoardingLeg = candidate.legs.some(leg => leg.mode === "bus" || leg.mode === "subway");
  useEffect(() => {
    if (!hasBoardingLeg || route.direction === "visit" || !/^c[1-9][0-9]*$/.test(candidate.candidate_id)
      || candidate.mode_evidence?.boarding_info) return;
    const access = route.route_access_token
      ? { id: route.route_request_id, token: route.route_access_token }
      : readRouteAccess(route.route_request_id);
    if (!access) return;
    const controller = new AbortController();
    void getReturnRoute(access, controller.signal, candidate.candidate_id).then(result => {
      if (!controller.signal.aborted && result.route_status === "ready") {
        const details = result.route_candidates.find(item => item.candidate_id === candidate.candidate_id);
        setBoardingCandidate(details);
        if (details?.mode_evidence?.boarding_info?.legs.some((leg) => leg.last_service?.status === "unknown")) {
          onLastServiceUnknown();
        }
      }
    }).catch(() => {
      // The base itinerary remains available when boarding data cannot be fetched.
    });
    return () => controller.abort();
  }, [candidate.candidate_id, candidate.mode_evidence?.boarding_info, route.direction, route.route_request_id, route.route_access_token, hasBoardingLeg, onLastServiceUnknown]);
  const boarding = candidate.mode_evidence?.boarding_info ??
    (boardingCandidate?.candidate_id === candidate.candidate_id ? boardingCandidate.mode_evidence?.boarding_info : undefined);
  return (
    <div className="border-t border-line-light bg-surface px-4 pb-4 pt-3" data-testid={`route-detail-${candidate.candidate_id}`}>
      <div className="mb-4 flex flex-wrap gap-x-4 gap-y-1 text-xs font-semibold text-muted">
        <span>총 {candidate.duration_min != null ? `${candidate.duration_min}분` : "시간 정보 없음"}</span>
        {candidate.fare_krw != null ? <span>{candidate.fare_krw.toLocaleString("ko-KR")}원</span> : null}
        {candidate.walk_m != null ? <span>{walkLabel(candidate.walk_m, route, candidate.walk_m_scope)}</span> : null}
        {candidate.transfers != null ? <span>환승 {candidate.transfers}회</span> : null}
      </div>

      {showCrowd ? <CrowdEvidence candidate={candidate} /> : null}

      <ol className="space-y-0" aria-label={`${candidate.summary} 상세 경로`}>
        {candidate.legs.map((leg, legIndex) => {
          const { label, Icon } = modeDetails(leg.mode);
          const transit = TRANSIT_MODES.has(leg.mode);
          const stops = leg.stops ?? [];
          const firstStop = stops[0];
          const boardingLeg = boarding?.legs.find(item => item.leg_index === legIndex);
          const arrivals = boardingLeg?.arrivals ?? [];
          const lastService = boardingLeg?.last_service;
          const lastStop = stops.at(-1);
          const elevators = leg.mode === "subway" ? candidate.elevator_status : undefined;
          const boardElevator = findStopElevator(elevators, firstStop, leg.line, "board");
          const alightElevator = findStopElevator(elevators, lastStop, leg.line, "alight");
          const [walkStart, walkEnd] = walkEndpoints(candidate, legIndex, route);
          const tone = leg.mode === "walk"
            ? "border-slate-400 bg-slate-500"
            : leg.mode === "bus" || leg.mode === "transit"
              ? "border-blue-500 bg-blue-600"
              : "border-violet-500 bg-violet-600";

          return (
            <li key={`${candidate.candidate_id}-detail-${legIndex}`} className="relative grid grid-cols-[2rem_1fr] gap-2.5 pb-4 last:pb-0">
              {legIndex < candidate.legs.length - 1 ? (
                <span className="absolute bottom-0 left-[0.94rem] top-7 border-l-2 border-dotted border-line-light" aria-hidden="true" />
              ) : null}
              <span className={`relative z-[1] grid h-8 w-8 place-items-center rounded-full border-2 border-surface text-white shadow-sm ${tone}`}>
                <Icon size={15} aria-hidden="true" />
              </span>
              <div className="min-w-0 rounded-xl bg-surface-muted/65 px-3 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <strong className="text-sm font-extrabold text-ink">
                    {transit && leg.line ? `${leg.line} ${label}` : label}
                  </strong>
                  <span className="rounded-chip bg-surface px-2 py-0.5 text-[11px] font-bold text-muted">
                    {leg.duration_min != null ? `${leg.duration_min}분` : "시간 정보 없음"}
                  </span>
                </div>

                {arrivals.some(arrival => arrival.bus_type || arrival.is_last) && (
                  <ul className="mt-1 flex flex-wrap gap-2 text-xs text-muted" aria-label="탑승 정보">
                    {arrivals.filter(arrival => arrival.bus_type || arrival.is_last).map(arrival => (
                      <li className="rounded-chip bg-surface px-2 py-0.5" key={arrival.arrival_order}>
                        {arrival.arrival_order}번 도착
                        {arrival.bus_type && " · " + { general: "일반버스", low_floor: "저상버스", articulated: "굴절버스" }[arrival.bus_type]}
                        {arrival.is_last === true && " · 막차"}
                      </li>
                    ))}
                  </ul>
                )}
                {leg.mode === "walk" ? (
                  <p className="mt-1.5 text-xs leading-relaxed text-muted">
                    <b className="text-ink">{walkStart}</b>에서 <b className="text-ink">{walkEnd}</b>까지 걸어서 이동
                  </p>
                ) : (
                  <div className="mt-2 space-y-2 text-xs">
                    <p className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded bg-brand px-1.5 py-0.5 text-[10px] font-extrabold text-white">승차</span>
                      <span className="min-w-0">
                        <b className="leading-5 text-ink">{stopName(firstStop, `${leg.line || label} 승차 지점`)}</b>
                        <StopElevatorInfo elevator={boardElevator} />
                      </span>
                    </p>
                    {transit && lastService?.status === "available" && lastService.departures.length > 0 ? (
                      <ul aria-label="막차 시각" className="space-y-1 text-muted">
                        {lastService.departures.map(({ departs_at, next_day, destination }) => (
                          <li key={JSON.stringify([departs_at, next_day, destination])}>
                            <b className="text-ink">막차 {next_day ? "다음 날 " : ""}{departs_at}</b>
                            {destination ? ` · 종착역 ${destination}` : null}
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    {stops.length > 2 ? (
                      <details className="ml-1 rounded-lg border border-line-light bg-surface px-2.5 py-2 text-muted">
                        <summary className="cursor-pointer font-bold text-ink">경유 정류장 {stops.length - 2}곳</summary>
                        <ol className="mt-2 space-y-1 border-l border-dashed border-line-light pl-3">
                          {stops.slice(1, -1).map((stop, stopIndex) => (
                            <li key={stop.id || `${stop.name}-${stopIndex}`}>{stop.name}</li>
                          ))}
                        </ol>
                      </details>
                    ) : null}
                    <p className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded bg-banner-dark px-1.5 py-0.5 text-[10px] font-extrabold text-white">하차</span>
                      <span className="min-w-0">
                        <b className="leading-5 text-ink">{stopName(lastStop, `${leg.line || label} 하차 지점`)}</b>
                        <StopElevatorInfo elevator={alightElevator} />
                      </span>
                    </p>
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
      {showAccessibilityDetails && candidate.unverified_segments?.length ? (
        <div className="mt-3 text-[11px] leading-relaxed text-muted">
          <p className="font-bold text-ink">확인하지 못한 정보</p>
          <ul className="mt-1 list-disc space-y-1 pl-3">
            {candidate.unverified_segments.map(({ type, reason }, index) => (
              <li key={`${type}-${index}`}>{reason}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {showAccessibilityDetails && candidate.elevator_status?.length ? (
        <p className="mt-3 text-[11px] text-muted">
          지하철 승강기 정보 출처: 서울교통공사 승강기 가동현황(공공누리)
        </p>
      ) : null}
    </div>
  );
}

export function ReturnRouteResults({ route: initialRoute, onEdit, fromLink, restoredCandidate }: {
  restoredCandidate?: string;
  route: ReadyRoute;
  onEdit: () => void;
  fromLink: boolean;
}) {
  const [lastServiceUnknownRouteId, setLastServiceUnknownRouteId] = useState<string>();
  const noteLastServiceUnknown = useCallback(
    () => setLastServiceUnknownRouteId(initialRoute.route_request_id),
    [initialRoute.route_request_id],
  );
  const [crowdFollowup, setCrowdFollowup] = useState<Partial<ReadyRoute>>({});
  const [assistantLabels] = useState(() => readAssistantRouteLabels(initialRoute.route_request_id));
  const route = withAssistantRouteLabels({ ...initialRoute, ...crowdFollowup }, assistantLabels);
  useEffect(() => {
    setCrowdFollowup({});
    if (initialRoute.crowd_status !== "pending" || initialRoute.is_mock) return;
    const access = readRouteAccess(initialRoute.route_request_id);
    if (!access) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    async function poll() {
      if (controller.signal.aborted) return;
      try {
        const update = await getReturnCrowd(access!, controller.signal);
        if (controller.signal.aborted || update.route_request_id !== initialRoute.route_request_id) return;
        if (update.crowd_status !== "pending") {
          const byId = new Map(update.candidate_evaluations?.map(item => [item.candidate_id, item]) ?? []);
          setCrowdFollowup({ ...update, route_candidates: initialRoute.route_candidates.map(candidate => ({
            ...candidate,
            crowd_evidence_v2: byId.get(candidate.candidate_id) ?? candidate.crowd_evidence_v2,
          })) });
          return;
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && (error.status === 410 || error.status === 409)) {
          setCrowdFollowup({ crowd_status: "expired" });
          return;
        }
      }
      attempts += 1;
      if (attempts < 6) timer = setTimeout(poll, 1500);
      else setCrowdFollowup({ crowd_status: "expired" });
    }
    timer = setTimeout(poll, 1500);
    return () => { controller.abort(); if (timer) clearTimeout(timer); };
  }, [initialRoute.route_request_id, initialRoute.crowd_status, initialRoute.is_mock]);
  // 한 번 받은 후보 전부(TMAP 최대 10·카카오 최대 20)에서 칩별 추천을 찾는다. 화면은 칩 5줄만 그린다.
  const candidates = route.route_candidates;
  const nearbyBasis = route.nearby_crowd_decision?.selection_basis ?? route.nearby_crowd_decision?.reason;
  const nearbyWinner = route.nearby_crowd_decision?.evaluations?.find(
    row => row.candidate_id === route.nearby_crowd_decision?.recommended_candidate_id
  );
  const lessCrowdedLabel = route.nearby_crowd_decision
    ? route.nearby_crowd_decision.status === "recommended" && route.nearby_crowd_decision.crowd_advantage === true
      ? nearbyBasis === "solo_quiet_official" || nearbyWinner?.level === "여유"
        ? "여유"
        : nearbyBasis === "historical_sdot_facility_point"
          ? "예상 보행 인파"
          : nearbyBasis === "historical_subway_onboard"
            ? "예상 차내 혼잡"
            : nearbyBasis === "crowd_zone_avoidance"
              ? "혼잡 구역 회피"
              : "혼잡 적음"
      : "혼잡도 안내"
    : "관측 구간 제안";
  const criteria = [
    { key: "fastest", label: "가장 빠른", Icon: Zap },
    { key: "min_walk", label: "도보 최소", Icon: Footprints },
    { key: "fewest_transfers", label: "환승 최소", Icon: ArrowLeftRight },
    { key: "less_crowded", label: lessCrowdedLabel, Icon: UsersRound },
    { key: "accessible", label: "이동 편한", Icon: Accessibility },
  ] as const;
  const [selectedPreference, setSelectedPreference] = useState<string>(restoredCandidate ?? (route.travel_mode === "car" ? candidates[0]?.candidate_id ?? "fastest" : "fastest"));
  const [expandedPreference, setExpandedPreference] = useState<string>();
  const [trafficReadings, setTrafficReadings] = useState<Record<string, ReadyRoute>>({});
  const [trafficLoading, setTrafficLoading] = useState<string | null>(null);
  const [trafficError, setTrafficError] = useState<{id: string; message: string} | null>(null);
  const choices = route.travel_mode === "car" ? candidates.map((candidate, index) => ({
    key: candidate.candidate_id,
    label: `자동차 경로 ${index + 1}`,
    Icon: CarFront,
    candidate,
    reason: "카카오가 제공한 자동차 경로 후보입니다.",
  })) : criteria.map(({ key, label, Icon }) => {
    const recommendation = recommendationForRoute(route, key);
    const candidate = recommendation?.status === "available"
      ? candidates.find((item) => item.candidate_id === recommendation.candidate_id)
      : undefined;
    const reason = key === "less_crowded" && route.crowd_decision && candidate
      ? "위 혼잡 비교 안내의 경로를 선택해요."
      : recommendation.reason;
    const sameAsFastest = key !== "fastest" && candidate?.candidate_id === recommendationForRoute(route, "fastest").candidate_id;
    return { key, label, Icon, candidate, reason: sameAsFastest ? `${reason} 가장 빠른 경로와 같은 후보예요.` : reason };
  });
  const selected = candidates.find(c => c.candidate_id === selectedPreference) ?? choices.find((choice) => choice.key === selectedPreference)?.candidate ?? candidates[0];
  const legacyDecision = route.observation_decision;
  const decision = legacyDecision?.scope === "observed_segments" &&
    !candidates.some((candidate) => candidate.candidate_id === legacyDecision.candidate_id)
    ? undefined : legacyDecision;
  const crowdDecision = route.crowd_decision;
  const crowdWinner = crowdDecisionCandidate(route);
  const crowdMode = crowdDecision?.crowd_recommendation_mode;
  const alternatives = crowdDecision?.schema_version === "crowd-d-v1" &&
    !route.is_mock && !crowdDecision.is_mock && crowdMode === "tradeoff_alternatives" &&
    crowdDecision.selection_status === "tradeoff_alternatives"
    ? candidates.filter((candidate) => crowdDecision.pareto_alternatives?.some(
        (alternative) => alternative.candidate_id === candidate.candidate_id,
      ))
    : [];
  const guide = decision?.guide;
  const selectedInfo = !crowdDecision && !route.is_mock && selected && guide?.routes[selected.candidate_id];
  const selectedTraffic = selected ? trafficReadings[JSON.stringify([route.route_request_id, selected.candidate_id])] : undefined;

  async function loadTraffic(candidateId: string) {
    const key = JSON.stringify([route.route_request_id, candidateId]);
    if (trafficReadings[key] || trafficLoading) return;
    const access = readRouteAccess(route.route_request_id);
    if (!access) {
      setTrafficError({id: candidateId, message: "이 경로의 추가 교통 정보를 조회할 수 없어요. 경로를 다시 찾아 주세요."});
      return;
    }
    setTrafficError(null);
    setTrafficLoading(candidateId);
    try {
      const result = await getSelectedReturnRoute(access, candidateId, new AbortController().signal);
      setTrafficReadings((current) => ({ ...current, [key]: result }));
    } catch (error) {
      setTrafficError({id: candidateId, message: error instanceof ApiError && error.status === 410
        ? "선택 경로 정보가 만료됐어요. 경로를 다시 찾아 주세요."
        : error instanceof ApiError && error.code === "BUS_IDENTIFICATION_PENDING"
          ? "버스 노선 확인이 지연되고 있어요. 잠시 후 다시 조회해 주세요."
          : "추가 교통 정보 조회에 실패했거나 시간이 초과됐어요."});
    } finally {
      setTrafficLoading(null);
    }
  }
  const origin = route.origin.name || route.origin.label;
  const destination = route.destination.name || route.destination.label;
  const isTmapRoute = route.provider?.toLowerCase() === "tmap";

  return (
    <>
      <RouteQueryTime queriedAt={initialRoute.queried_at} />
      {!crowdDecision && route.crowd_status === "pending" && (
        <section className="rounded-card border border-line-light bg-surface p-3 text-sm" aria-label="혼잡 비교 확인 중">
          <strong>혼잡 비교를 확인하고 있어요</strong>
          <p className="mt-1 text-text-secondary">일반 경로와 선택 기능은 바로 이용할 수 있어요.</p>
        </section>
      )}
      {!crowdDecision && route.crowd_status === "failed" && <p role="status">혼잡 비교에 실패했어요. 일반 경로는 계속 이용할 수 있어요.</p>}
      {!crowdDecision && route.crowd_status === "expired" && <p role="status">혼잡 비교 확인 시간이 끝났어요. 일반 경로는 계속 이용할 수 있어요.</p>}
      {crowdDecision && (
        <section className="rounded-card border border-line-light bg-surface p-3 text-sm" aria-label="대안 D 혼잡 비교 안내">
          <div className="flex flex-wrap items-center gap-2">
            <strong>{crowdWinner ? crowdDecision.badge?.label ?? (
              crowdMode === "historical_subway_conditional" ? "과거 차내 기준 제안"
                : crowdMode === "live_parity_fastest_fallback" ? "혼잡 비슷 · 빠른 경로" : "실시간 관측 구간 제안"
            ) : "혼잡 비교 안내"}</strong>
            <span className="rounded-chip bg-surface-subtle px-2 py-0.5 text-xs font-semibold text-muted">
              {crowdWinner && (crowdMode === "live_observed_advantage" || crowdMode === "live_parity_fastest_fallback")
                ? "실시간 관측"
                : crowdWinner && crowdMode === "historical_subway_conditional"
                  ? "과거 통계"
                  : alternatives.length > 1
                    ? "대안 병렬"
                    : "부분 안내"}
            </span>
          </div>
          <p className="mt-1 text-text-secondary">{buildCrowdDecisionSummary(crowdDecision, candidates, crowdWinner, route.is_mock)}</p>
          {alternatives.length > 1 && <ul aria-label="혼잡 비교 대안" className="mt-2 flex flex-wrap gap-2">
            {alternatives.map((candidate) => <li key={candidate.candidate_id}>
              <button type="button" aria-pressed={selected?.candidate_id === candidate.candidate_id}
                className="rounded-chip border border-line-light px-3 py-2 font-semibold"
                onClick={() => {
                  setSelectedPreference(candidate.candidate_id);
                  setExpandedPreference(undefined);
                  setTrafficError(null);
                }}>
                {candidates.indexOf(candidate) + 1}번 경로 선택
                {candidate.duration_min != null ? ` · ${candidate.duration_min}분` : ""}
              </button>
              <p className="mt-1 text-xs text-muted">{[...new Set(
                crowdDecision.pareto_alternatives?.filter((item) => item.candidate_id === candidate.candidate_id)
                  .map((item) => item.signal.startsWith("subway_") ? "과거 차내 통계"
                    : item.signal === "citydata_p" ? "제공 도보 구간 관측"
                    : item.signal === "citydata_s" ? "역 주변 관측" : "실시간 관측 구간"),
              )].join(" · ")}</p>
            </li>)}
          </ul>}
          {crowdWinner && (() => {
            const picked = crowdWinner;
            const fastest = candidates.find((c) => c.candidate_id === crowdDecision.fastest_candidate_id) ?? candidates[0];
            const extraMin = fastest && picked.duration_min != null && fastest.duration_min != null
              ? Math.max(0, Math.round(picked.duration_min - fastest.duration_min))
              : null;
            return (
              <p className="mt-1 text-xs text-muted">
                {picked.duration_min != null ? `소요시간 ${picked.duration_min}분` : ""}
                {extraMin != null && extraMin > 0 ? ` · 최단보다 ${extraMin}분 추가` : ""}
                {picked.transfers != null ? ` · 환승 ${picked.transfers}회` : ""}
              </p>
            );
          })()}
          {(crowdDecision.compared_ids?.length || crowdDecision.uncompared_eligible_ids?.length) ? (
            <p className="mt-1 text-xs text-muted">
              비교 후보 {crowdDecision.compared_ids?.length ?? 0}개
              {crowdDecision.uncompared_eligible_ids?.length
                ? ` · 미비교 후보 ${crowdDecision.uncompared_eligible_ids.length}개`
                : ""}
              {crowdDecision.uncompared_reasons && Object.keys(crowdDecision.uncompared_reasons).length > 0
                ? ` (${Object.entries(crowdDecision.uncompared_reasons).map(([cid, r]) => {
                    const idx = candidates.findIndex((c) => c.candidate_id === cid);
                    return `${idx >= 0 ? `${idx + 1}번` : cid}: ${crowdExclusionReason(r)}`;
                  }).join(", ")})`
                : ""}
            </p>
          ) : null}
          {crowdDecision.limitations && crowdDecision.limitations.length > 0 && (
            <p className="mt-1 text-xs text-muted">데이터 한계: {crowdDecision.limitations.join(" · ")}</p>
          )}
          <p className="mt-1 text-[11px] text-muted">전체 경로의 혼잡 우위가 아닌 비교 가능한 구간·근거 기준 안내입니다.</p>
        </section>
      )}
      <div className="relative">
        <RouteMap route={route} candidate={selected} />
        {origin || destination ? (
          <div className="pointer-events-none absolute inset-x-3 top-3 flex items-start justify-between gap-2.5">
            {origin ? (
              <span className="inline-flex max-w-[48%] items-center gap-1.5 rounded-chip border border-brand/30 bg-surface/95 py-1 pl-1.5 pr-2.5 text-xs font-bold text-ink shadow-md backdrop-blur-sm">
                <span className="shrink-0 rounded-chip bg-brand px-2 py-0.5 text-[10px] font-extrabold text-surface">출발</span>
                <span className="truncate">{origin}</span>
              </span>
            ) : null}
            {destination ? (
              <span className="ml-auto inline-flex max-w-[48%] items-center gap-1.5 rounded-chip border border-brand/30 bg-surface/95 py-1 pl-1.5 pr-2.5 text-xs font-bold text-ink shadow-md backdrop-blur-sm">
                <span className="shrink-0 rounded-chip bg-banner-dark px-2 py-0.5 text-[10px] font-extrabold text-surface">도착</span>
                <span className="truncate">{destination}</span>
              </span>
            ) : null}
          </div>
        ) : null}
      </div>

      {isTmapRoute ? (
        <div className="bg-surface-muted/80 px-4 py-1.5 text-right text-[11px] font-semibold text-muted">
          경로 정보: TMAP
        </div>
      ) : null}

      <section
        aria-labelledby="return-results-heading"
        className={`relative ${isTmapRoute ? "mt-0" : "-mt-3"} space-y-3 rounded-t-[24px] border-t border-line-light bg-surface px-4 pb-4 pt-2.5 shadow-[0_-6px_20px_rgba(10,16,31,0.06)]`}
      >
        <div className="mx-auto h-1 w-9 rounded-chip bg-line-light" aria-hidden="true" />
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
          <h2 id="return-results-heading" className="flex items-center gap-1.5 text-base font-black tracking-tight text-ink">
            <Sparkles size={17} className="fill-brand text-brand" aria-hidden="true" />
            <span className="rounded-chip bg-brand px-2 py-0.5 text-[11px] font-extrabold text-surface">AI</span>
            <span>{route.travel_mode === "car" ? "자동차 경로 비교 · 카카오" : "추천 경로 비교"}</span>
          </h2>
          <span className="inline-flex items-center gap-1 text-xs font-medium text-muted">
            <Clock size={13} aria-hidden="true" /> 지금 출발 · {modeDetails(route.travel_mode).label}
          </span>
        </div>
        <p className="text-xs text-muted">{route.travel_mode === "car" ? "카카오가 제공한 실제 도로 경로입니다. 도보·환승 기준은 적용되지 않습니다." : "5가지 기준으로 나에게 맞는 경로를 비교해 보세요."}</p>

        <RouteNotices
          notices={route.notices}
          placement="summary"
          lastServiceUnknown={lastServiceUnknownRouteId === route.route_request_id || candidates.some((candidate) =>
            candidate.mode_evidence?.boarding_info?.legs.some((leg) => leg.last_service?.status === "unknown"))}
        />

        {!crowdDecision && !route.is_mock && decision && <section aria-label="관측 구간 혼잡 비교" className="space-y-3 rounded-card border border-line-light bg-surface p-4 text-sm text-ink">
          <h3 className="font-bold">{decision.scope === "observed_segments" ? "관측 구간 기준 경로 제안" : guide?.title ?? "일반 경로 안내"}</h3>
          {guide?.summary && <p className="break-keep rounded-xl bg-surface-muted p-3 font-semibold leading-relaxed">{guide.summary}</p>}
          <p>{decision.message}</p>
          {guide && guide.differences.length > 2 && <details>
            <summary className="cursor-pointer py-2">구간별 차이 모두 보기</summary>
            {guide.differences.map(text => <p className="py-1" key={text}>{text}</p>)}
          </details>}
          <p className="text-xs text-muted">서울시 CityData · 조회 당시 확인한 도보와 역 주변만 표시해요. 전체 경로가 덜 혼잡하다는 뜻은 아니에요. 첫·끝 접근 도보를 포함한 미관측 구간과 차량 내부의 혼잡은 알 수 없어요.</p>
          {guide && <details>
            <summary className="cursor-pointer py-2 font-bold">경로별 이동 시간과 혼잡 확인 ({candidates.length}개)</summary>
            {candidates.map(c => {
              const id = c.candidate_id;
              const info = guide.routes[id];
              const cost = decision.costs[id];
              const signals = decision.signals[id];
              if (!info || !cost) return null;
              const stamps = [...new Set([...(signals?.P.area_observations ?? []), ...(signals?.S.area_observations ?? [])].map(a => a[1]))];
              return <article key={id} className="space-y-1 border-t border-line-light py-3">
                <h4 className="font-bold">{info.label} · {cost.extra_minutes ? "최단보다 " + cost.extra_minutes + "분 더" : "최단 시간"}</h4>
                <p>{c.legs.map(l => l.line || modeDetails(l.mode).label).join(" → ")}</p>
                <p>도보 {info.walk} · 역 주변 {info.station}</p>
                {signals?.P.access_missing?.some(Boolean) && <p className="text-xs text-muted">출발 또는 도착 도보 일부가 빠져 있어요.</p>}
                {!cost.within_detour && <p>이동 시간이 길어 혼잡 비교에서 제외했어요.</p>}
                {stamps.length > 0 && <p className="text-xs text-muted">{stamps.map(observedTime).join(" · ")}</p>}
                <button type="button" disabled={route.direction !== "return"} className="min-h-11 font-bold underline" onClick={() => {
                  setSelectedPreference(id);
                  setExpandedPreference(undefined);
                  setTrafficError(null);
                  document.getElementById("return-traffic")?.scrollIntoView?.({block: "start"});
                }}>이 경로 선택</button>
              </article>;
            })}
          </details>}
        </section>}
        {candidates.length ? (
          <ol className="space-y-2.5">
            {choices.map(({ key, label, Icon, candidate, reason }, index) => {
              const active = key === selectedPreference;
              const expanded = key === expandedPreference;

              if (!candidate) return (
                <li key={key} className="rounded-card border border-line-light bg-surface-muted/60 px-4 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <strong className="inline-flex items-center gap-1 text-sm font-extrabold text-ink"><Icon size={15} className="text-brand" aria-hidden="true" />{label}</strong>
                    {!(key === "less_crowded" && route.nearby_crowd_decision) && (
                      <span className="rounded-chip bg-surface px-2.5 py-1 text-xs font-bold text-muted">{key === "less_crowded" && (crowdDecision || route.observation_decision) ? (alternatives.length > 1 ? "대안 병렬" : "추천 보류") : "준비 중"}</span>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-muted">{reason}</p>
                </li>
              );

              const accessibilityBadge = key === "accessible" ? accessibilityBadgeLabel(candidate) : undefined;
              return (
                <li
                  key={key}
                  className={`overflow-hidden rounded-card border shadow-sm transition-colors ${
                    active ? "border-brand bg-surface-soft/55" : "border-line-light bg-surface hover:border-brand/40"
                  }`}
                >
                  <button
                    type="button"
                    aria-pressed={active}
                    aria-expanded={expanded}
                    onClick={() => {
                      setSelectedPreference(key);
                      setTrafficError(null);
                      setExpandedPreference((current) => current === key ? undefined : key);
                    }}
                    className="w-full space-y-2.5 px-3.5 py-3 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-brand"
                  >
                    <span className="flex items-start gap-2.5">
                      <span
                        aria-hidden="true"
                        className={`rounded-lg px-2 py-1 text-xs font-extrabold ${
                          active ? "bg-brand text-surface" : "bg-surface-soft text-brand"
                        }`}
                      >
                        {String(index + 1).padStart(2, "0")}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
                          <span className="inline-flex items-center gap-1 text-sm font-extrabold text-ink"><Icon size={15} className="text-brand" aria-hidden="true" />{label} · {candidate.summary}</span>
                          {index === 0 && route.completed_valid_route && !((crowdDecision || route.observation_decision) && key === "less_crowded") ? (
                            <span className="inline-flex items-center gap-1 rounded-chip bg-brand px-2 py-0.5 text-[10px] font-extrabold text-surface">
                              <Crown size={11} aria-hidden="true" /> 추천
                            </span>
                          ) : null}
                          {accessibilityBadge ? (
                            <span className={`rounded-chip px-2 py-0.5 text-[11px] font-bold ${
                              candidate.accessible_status === "verified" ? "bg-brand text-surface" : "bg-surface text-muted"
                            }`}>
                              {accessibilityBadge}
                            </span>
                          ) : null}
                        </span>
                        <span className="mt-1 block text-[11px] text-muted">{reason}</span>
                        <span className="mt-1 flex flex-wrap gap-x-2.5 gap-y-1 text-xs text-muted">
                          <span className="inline-flex items-center gap-1">
                            <Footprints size={13} aria-hidden="true" />
                            {candidate.walk_m != null
                              ? walkLabel(candidate.walk_m, route, candidate.walk_m_scope)
                              : "도보 정보 없음"}
                          </span>
                          <span className="inline-flex items-center gap-1">
                            <BusFront size={13} aria-hidden="true" />
                            {candidate.transfers != null ? `환승 ${candidate.transfers}회` : "환승 정보 없음"}
                          </span>
                        </span>
                      </span>
                      <span className="flex shrink-0 flex-col items-end gap-1 whitespace-nowrap">
                        <span className="flex items-center gap-0.5 font-display text-2xl font-black tracking-tight text-brand">
                          {candidate.duration_min != null ? `${candidate.duration_min}분` : "시간 정보 없음"}
                        </span>
                        <span className="inline-flex items-center gap-0.5 text-[10px] font-bold text-muted">
                          {expanded ? "상세 접기" : "상세보기"}
                          <ChevronDown size={12} className={`transition-transform ${expanded ? "rotate-180" : ""}`} aria-hidden="true" />
                        </span>
                      </span>
                    </span>
                    <span className="flex flex-wrap items-center gap-x-1 gap-y-1.5 pl-1">
                      {candidate.legs.map((leg, legIndex) => {
                        const { label, Icon } = modeDetails(leg.mode);
                        return (
                          <span key={legIndex} className="inline-flex items-center gap-1">
                            {legIndex > 0 ? <span className="text-xs text-muted" aria-hidden="true">···</span> : null}
                            <span
                              className={`inline-flex items-center gap-1 rounded-chip px-2.5 py-0.5 text-[11px] font-bold ${
                                leg.mode === "walk"
                                  ? "bg-surface-muted text-muted"
                                  : "bg-surface-soft text-brand"
                              }`}
                            >
                              <Icon size={12} aria-hidden="true" /> {label}
                              {leg.line
                                ? ` ${leg.line}`
                                : leg.duration_min != null
                                  ? ` ${leg.duration_min}분`
                                  : " 시간 정보 없음"}
                            </span>
                          </span>
                        );
                      })}
                    </span>
                  </button>
                  {expanded ? <RouteDetail candidate={candidate} route={route} onLastServiceUnknown={noteLastServiceUnknown} showCrowd={route.score_version === "crowd-v2" && route.crowd_evidence_kind === "observed" && !route.is_mock} showAccessibilityDetails={key === "accessible"} /> : null}
                </li>
              );
            })}
          </ol>
        ) : (
          <p role="status" className="rounded-card border border-line-light bg-surface p-3.5 text-sm text-muted">표시할 경로가 없어요.</p>
        )}

        {route.direction === "return" && selected ? (
          <section id="return-traffic" aria-label="선택 경로 추가 교통 정보" className="space-y-2 rounded-card border border-line-light bg-surface px-3.5 py-3 text-xs text-muted">
            <h3 className="text-sm font-extrabold text-ink">선택 경로 추가 교통 정보</h3>
            {selectedInfo && <div className="space-y-1 rounded-xl bg-surface-muted p-3 text-sm text-ink">
              <strong>{selectedInfo.label}</strong>
              <p>도보 {selectedInfo.walk} · 역 주변 {selectedInfo.station}</p>
              {selected.legs.some(l => l.mode === "subway") && <p>추가 정보에서 승차역의 요일별 차내 혼잡 과거 평균을 확인할 수 있어요. 방향이나 역이 불분명하면 일부 자료가 없을 수 있어요.</p>}
              {selected.legs.some(l => l.mode === "bus") && <p>버스 차내 혼잡과 도로 소통은 따로 확인하세요.</p>}
            </div>}
            {route.travel_mode !== "car" && <label className="block font-bold text-ink">전체 후보에서 경로 선택
              <select className="mt-1 block min-h-11 w-full min-w-0 max-w-full rounded-lg border border-line-strong bg-white px-2 text-sm"
                value={selected.candidate_id} onChange={event => {
                  setSelectedPreference(event.target.value);
                  setExpandedPreference(undefined);
                  setTrafficError(null);
                }}>
                {candidates.map((c,i) => <option key={c.candidate_id} value={c.candidate_id}>
                  경로 {i+1} · {c.duration_min != null ? c.duration_min + "분" : "시간 미확인"} · {c.legs.map(l => l.line || modeDetails(l.mode).label).join(" → ")}
                </option>)}
              </select>
            </label>}
            <p>버스 차내 혼잡과 주변 돌발정보는 혼잡 추천 점수나 경로 제외에 반영하지 않아요.</p>
            <button type="button" disabled={trafficLoading !== null || Boolean(selectedTraffic)}
              onClick={() => void loadTraffic(selected.candidate_id)}
              className="rounded-chip border border-brand/35 px-3 py-1.5 font-bold text-brand disabled:opacity-60">
              {selectedTraffic ? "조회 완료" : trafficLoading ? "조회 중" : "추가 교통 정보 확인"}
            </button>
            {trafficError?.id === selected.candidate_id ? <p role="status">{trafficError.message}</p> : null}
            {selectedTraffic ? (() => {
              const bus = selectedTraffic.route_candidates.find((candidate) => candidate.candidate_id === selected.candidate_id)?.mode_evidence?.bus_crowding;
              const incidents = selectedTraffic.traffic_incidents_reference;
              const road = selectedTraffic.road_traffic_observation;
              const onboard = selectedTraffic.subway_onboard_reference;
              const experimental = selectedTraffic.multisource_experiment;
              const roadCandidate = road?.candidate_road_observations?.find((item) => item.candidate_id === selected.candidate_id);
              return <div className="space-y-2">
                {!crowdDecision && experimental?.candidate_id === selected.candidate_id && <div className="rounded-card border border-line-light p-3 text-sm" aria-label="과거 혼잡 비교 실험">
                  <strong>과거 자료 연결 실험</strong>
                  <p>현재 추천은 그대로 유지됩니다. {experimental.public_csv === "available" ? "공개 승하차 자료가 설치돼 있습니다." : "공개 승하차 자료가 설치되지 않았거나 읽을 수 없습니다."}</p>
                  <p>접근 도보와 대기시간이 확인되지 않아 자동 탑승 시간대와 이 자료에 따른 경로 제안은 보류합니다.</p>
                  {experimental.limitations.map((item) => <p key={item}>{item}</p>)}
                </div>}
                <div>
                  <strong className="text-sm text-ink">지하철 차내 혼잡 참고</strong>
                  <p>서울교통공사 2026년 3분기 시간대별 30분 평균 자료입니다. 열차 정원 대비 승차 인원 비율로, 실시간 열차나 역 주변 인파 혼잡과 다르며 추천 점수에는 반영하지 않아요.</p>
                  {onboard?.comparison && <FirstBoardingComparison key={JSON.stringify([route.route_request_id, selected.candidate_id])} requestId={route.route_request_id} order={candidates.map(c => c.candidate_id)}
                    onHandoff={() => rememberBoardingView({route, candidate:selected.candidate_id, fromLink})}
                    data={onboard.comparison} current={selected.candidate_id} />}
                  {onboard?.status === "not_applicable" ? <p>지하철 구간 없음</p>
                    : onboard?.legs?.length ? onboard.legs.map((leg) =>
                      leg.station_directions?.length ? (
                        <details key={selected.candidate_id + "-" + leg.leg_index} className="mt-2">
                          <summary className="cursor-pointer py-2 font-semibold">
                            {leg.board_station}역 · 승차 방향 미확정 · 방향별 과거 평균 보기
                          </summary>
                          <p>승차역을 통과한 열차의 통계입니다. 이 경로의 탑승 방향이나 현재 혼잡도를 뜻하지 않아요.</p>
                          {leg.station_directions.map(row => <SubwayProfile key={row.direction}
                            line={selected.legs[leg.leg_index]?.line}
                            leg={{...leg, direction: row.direction, profiles: row.profiles}} />)}
                        </details>
                      ) :
                      leg.profiles?.length || (leg.slots && leg.slots.length > 1) ? <SubwayProfile
                        key={selected.candidate_id + "-" + leg.leg_index} leg={leg} line={selected.legs[leg.leg_index]?.line} /> : <p key={leg.leg_index}>지하철 구간 {leg.leg_index + 1}: {leg.status === "partial"
                        ? `${leg.board_station} 통과 열차 과거 평균 ${leg.value_pct}% (${leg.day_kind} ${leg.time_slot}, ${leg.direction}); 전체 탑승 구간은 미관측`
                        : subwayUnavailable(leg.reason)}</p>)
                    : <p>차내 혼잡 미관측</p>}
                </div>
                <div>
                  <strong className="text-ink">탑승 예정 버스 혼잡</strong>
                  {route.travel_mode === "car" ? <p>버스 구간 없음</p> : bus?.legs?.length ? bus.legs.map((leg) => {
                    const vehicle = leg.vehicle_reference;
                    const matched = vehicle?.matched_arrivals ?? [];
                    const distribution = Object.entries(vehicle?.distribution ?? {}).map(([level, count]) => `${level} ${count}대`).join(" · ");
                    return <div key={leg.leg_index}>
                      {leg.reason === "bis_identification_pending" && <p>버스 노선 확인이 지연돼 차내 혼잡은 아직 알 수 없어요.</p>}
                      {leg.reason === "stop_sequence_unmatched" && <p>정류장 순서가 일치하지 않아 탑승 차량을 확인할 수 없어요.</p>}
                      {leg.reason === "route_name_unmatched" && <p>버스 노선이 확인되지 않았어요.</p>}
                      <p>{selected.legs[leg.leg_index]?.line || ("버스 구간 " + (leg.leg_index + 1))}: {leg.arrivals?.map((item) => `${item.arrival_order}번째 도착 예정 ${item.crowding}`).join(" · ") || "도착 정보 미관측"} · 조회 {observedTime(leg.fetched_at)}</p>
                      {matched.length ? <p>차량 ID 직접 일치: {matched.map((item) => `${item.arrival_order}번째 도착 차량 ${item.crowding} (측정 ${observedTime(item.observed_at)})`).join(" · ")}</p>
                        : distribution ? <p>탑승 차량 미확인 · 해당 노선 운행 차량 분포 {distribution} (혼잡 측정 {observedTime(vehicle?.latest_observed_at)}, 관측 {vehicle?.crowding_vehicle_count}/{vehicle?.observed_vehicle_count}대)</p>
                        : <p>{vehicle?.status === "timeout" ? "차량 위치 조회 시간 초과" : vehicle?.status === "failed" ? "차량 위치 조회 실패" : vehicle?.status === "unavailable" ? "차량 위치 조회 설정 없음" : "신선한 차량 혼잡 미관측"}</p>}
                    </div>;
                  }) : <p>{bus?.status === "timeout" ? "조회 시간 초과" : bus?.status === "failed" ? "조회 실패" : bus?.status === "unsupported" ? "지원 범위 밖" : "탑승 예정 버스 혼잡 미관측"}</p>}
                  <p>버스 차내 혼잡 참고 정보입니다. 도로 소통과 다르며 실제 탑승 시점은 보장하지 않아요.</p>
                </div>
                <div>
                  <strong className="text-ink">탑승 구간 도로 소통 참고</strong>
                  {road?.status === "unsupported" ? <p>도로 경로선이 없어 소통을 확인할 수 없어요.</p>
                    : road?.status === "disabled" ? <p>도로 소통 조회 비활성</p>
                    : road?.status === "unavailable" ? <p>도로 소통 자료 또는 이용 권한 없음</p>
                    : road?.status === "timeout" ? <p>도로 소통 조회 시간 초과</p>
                    : road?.status === "failed" ? <p>도로 소통 조회 실패</p>
                    : roadCandidate ? <>
                      <p>버스 거리 {roadCandidate.bus_distance_m === null ? "미확인" : `${roadCandidate.bus_distance_m}m`} 중 관측 {roadCandidate.observed_distance_m}m · 거리 관측률 {roadCandidate.distance_coverage === null ? "산출 불가" : `${Math.round(roadCandidate.distance_coverage * 100)}%`}</p>
                      <p>버스 시간 {roadCandidate.bus_duration_min === null ? "미확인" : `${roadCandidate.bus_duration_min}분`} · 시간 관측률 미확인(링크별 버스 실측 시간 없음)</p>
                      {roadCandidate.legs.map((leg, index) => <p key={index}>버스 구간 {index + 1}: {leg.status === "mapped" ? `검증 링크 ${leg.interior_link_count}개` : `미관측 ($도로 연결 근거 부족)`}{leg.links.filter((link) => leg.status === "mapped" && link.road_level).map((link) => ` · ${link.road_level} ${link.speed_kmh}km/h, 조회 ${observedTime(link.received_at)}`).join("")}</p>)}
                      {road?.link_budget_exceeded ? <p>조회당 8개 링크 제한으로 일부 구간은 미관측입니다.</p> : null}
                    </> : <p>도로 소통 미관측</p>}
                  <p>도로 정보는 추천 점수나 경로 제외에 반영하지 않아요. 조회 시각은 원천 측정 시각과 다를 수 있어요.</p>
                </div>
                <NearbyIncidents reading={incidents} />
              </div>;
            })() : null}
          </section>
        ) : null}

        {!route.observation_decision && route.score_version === "crowd-v2" && !route.is_mock &&
          (route.crowd_evidence_kind === "observed" ||
            ["timeout", "failed", "budget_exceeded"].includes(route.crowd_collection_diagnostics?.status ?? "")) &&
          (candidates.some(hasObservation) || route.crowd_collection_diagnostics?.status || route.excluded_candidates?.length) ? (
          <section aria-label="경로별 혼잡 관측 진단" className="space-y-2 rounded-card border border-line-light bg-surface px-3.5 py-3">
            <h3 className="text-sm font-extrabold text-ink">경로별 혼잡 관측 진단</h3>
            <p className="text-xs text-muted">추천이 보류되어도 확인된 보행 구간과 역 주변 인구 혼잡을 볼 수 있어요. 전체 경로 혼잡이나 객차 내부 혼잡을 뜻하지 않아요.</p>
            {route.crowd_comparison_status === "compared" ? (
              <p className="text-xs font-semibold text-ink">
                {route.comparison_scope === "comparable_subset" ||
                  (route.ranked_comparable_candidate_ids?.length ?? candidates.length) < candidates.length
                  ? `전체 ${candidates.length}개 중 ${route.ranked_comparable_candidate_ids?.length ?? 0}개 후보만 비교한 추천이에요.`
                  : `전체 ${candidates.length}개 후보를 비교한 추천이에요.`}
              </p>
            ) : <p className="text-xs text-muted">{crowdUnavailableReason(route.crowd_comparison_reason)} 일반 경로는 계속 이용할 수 있어요.</p>}
            {route.crowd_collection_diagnostics?.status === "timeout" ? <p className="text-xs text-muted">혼잡 조회가 시간 안에 끝나지 않아 관측률을 확정하지 않았어요.</p> : null}
            {route.crowd_collection_diagnostics?.status === "failed" ? <p className="text-xs text-muted">혼잡 조회에 실패해 관측률을 확정하지 않았어요.</p> : null}
            {route.crowd_collection_diagnostics?.coverage_gap ? (
              <p className="text-xs text-muted">후보 간 관측률 격차: 보행 시간 {coveragePercent(route.crowd_collection_diagnostics.coverage_gap.P_time_rate)}, 거리 {coveragePercent(route.crowd_collection_diagnostics.coverage_gap.P_distance_rate)}, 역 주변 {coveragePercent(route.crowd_collection_diagnostics.coverage_gap.S_rate)}</p>
            ) : null}
            {route.crowd_collection_diagnostics?.common_observed_area_codes?.length ? (
              <p className="text-xs text-muted">모든 후보의 공통 관측 구역: {route.crowd_collection_diagnostics.common_observed_area_codes.join(", ")}</p>
            ) : null}
            {candidates.map((candidate, index) => (
              <details key={candidate.candidate_id} className="rounded-lg border border-line-light px-2.5 py-2">
                <summary className="cursor-pointer text-xs font-bold text-ink">경로 {index + 1} · {candidate.summary} · {route.ranked_comparable_candidate_ids?.includes(candidate.candidate_id) ? "비교 대상" : "비교 제외·보류"}</summary>
                <div className="mt-2 space-y-2">
                  {hasObservation(candidate) ? <CrowdEvidence candidate={candidate} showScore={false} /> : <p className="text-xs text-muted">관측 정보 없음</p>}
                  {candidate.crowd_evidence_v2?.first_access_walk_missing || candidate.crowd_evidence_v2?.last_access_walk_missing ? (
                    <p className="text-xs text-muted">첫·끝 접근 도보 중 제공되지 않은 구간이 있어 전체 보행 혼잡은 확인할 수 없어요.</p>
                  ) : null}
                  {route.excluded_candidates?.find((item) => item.candidate_id === candidate.candidate_id)?.reasons?.length ? (
                    <p className="text-xs text-muted">비교 제외·보류 사유: {route.excluded_candidates.find((item) => item.candidate_id === candidate.candidate_id)!.reasons.map(crowdExclusionReason).join(" · ")}</p>
                  ) : null}
                  {(() => {
                    const diagnostic = route.crowd_collection_diagnostics?.candidate_area_observation?.find((item) => item.candidate_id === candidate.candidate_id);
                    if (!diagnostic) return null;
                    return <div className="space-y-1 text-xs text-muted">
                      <p>제공 도보 {diagnostic.provided_walk_distance_m ?? "?"}m / {diagnostic.provided_walk_minutes ?? "?"}분 중 관측 {diagnostic.observed_walk_distance_m ?? "?"}m / {diagnostic.observed_walk_minutes ?? "?"}분</p>
                      <p>역 주변 관측 {diagnostic.station_fresh_points ?? "?"}/{diagnostic.station_target_points ?? "?"}점 · 점수 반영 {diagnostic.station_scored_points ?? "?"}점</p>
                      <p>공통 구역: {diagnostic.common_observed_area_codes?.join(", ") || "없음"} · 일부 후보만 관측한 구역: {diagnostic.individual_observed_area_codes?.join(", ") || "없음"}</p>
                      {lossText(diagnostic.walk_loss_distance_m) ? <p>도보 미관측: {lossText(diagnostic.walk_loss_distance_m)}</p> : null}
                      {lossText(diagnostic.station_loss_points, "점") ? <p>역 미관측: {lossText(diagnostic.station_loss_points, "점")}</p> : null}
                      {diagnostic.areas?.length ? <ul className="space-y-0.5" aria-label="구역별 관측 범위">
                        {diagnostic.areas.map((area) => <li key={area.area_id}>{area.area_id}: 도보 {area.observed_walk_distance_m}/{area.walk_distance_m}m, {area.observed_walk_minutes}/{area.walk_minutes}분 · 역 {area.station_fresh_points}/{area.station_target_points}점{area.walk_loss_reason ? ` · 도보 ${LOSS_LABELS[area.walk_loss_reason] ?? "미관측"}` : ""}{lossText(area.station_loss_points, "점") ? ` · 역 ${lossText(area.station_loss_points, "점")}` : ""}</li>)}
                      </ul> : null}
                    </div>;
                  })()}
                </div>
              </details>
            ))}
          </section>
        ) : null}

        <RouteNotices notices={route.notices} placement="details" />
        {route.travel_mode !== "car" ? (
          <details className="rounded-xl border border-brand/20 bg-surface-soft/40 px-3 py-2.5 text-xs text-muted">
            <summary className="cursor-pointer font-bold text-ink">혼잡도는 어떻게 판단하나요?</summary>
            <div className="mt-3 space-y-2">
              <div className="flex items-start gap-3 rounded-xl bg-surface px-3 py-3">
                <MapPinned size={18} className="mt-0.5 shrink-0 text-brand" aria-hidden="true" />
                <div className="min-w-0"><h3 className="text-sm font-bold text-ink">주변 혼잡도 확인</h3><p className="mt-1 leading-5">축제 주변 1km 이내의 지하철역과 버스 정류장을 서울시 실시간 인파 정보와 비교해요.</p></div>
              </div>
              <div className="flex items-start gap-3 rounded-xl bg-surface px-3 py-3">
                <Route size={18} className="mt-0.5 shrink-0 text-brand" aria-hidden="true" />
                <div className="min-w-0"><h3 className="text-sm font-bold text-ink">이동 가능한 경로 확인</h3><p className="mt-1 leading-5">실제로 이용할 수 있는 경로인지, 지나치게 돌아가는 길은 아닌지 확인해요.</p></div>
              </div>
              <div className="flex items-start gap-3 rounded-xl bg-surface px-3 py-3">
                <UsersRound size={18} className="mt-0.5 shrink-0 text-brand" aria-hidden="true" />
                <div className="min-w-0"><h3 className="text-sm font-bold text-ink">추가 혼잡 정보 확인</h3><p className="mt-1 leading-5">필요한 경우 과거 보행 인파와 지하철 1~8호선 차내 혼잡도도 참고해요.</p></div>
              </div>
              <p className="px-1 pt-1 leading-5">충분한 혼잡도 차이와 이동 근거가 확인된 경우에만 추천해요. 정보가 부족하면 추천하지 않을 수 있어요.</p>
            </div>
          </details>
        ) : null}

        <button
          type="button"
          onClick={onEdit}
          className="rounded-chip border border-brand/35 bg-surface px-3.5 py-1.5 text-xs font-bold text-brand transition-colors hover:bg-surface-soft"
        >
          {fromLink ? "다른 경로 찾기" : "입력 수정"}
        </button>
      </section>
    </>
  );
}
