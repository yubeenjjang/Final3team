import { apiGet, apiPost } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

export type ReturnRouteRequest = components["schemas"]["ReturnRouteRequest"];
export type RoutePreference = ReturnRouteRequest["route_preference"];
export type RouteDirection = "visit" | "return";

export const MOCK_SCENARIOS = [
  { value: "", label: "기본" },
  { value: "sync_ready", label: "즉시 완료" },
  { value: "async_unavailable", label: "경로 없음" },
  { value: "async_timeout", label: "시간 초과" },
  { value: "overloaded", label: "요청 과부하" },
] as const;

export type MockScenario = (typeof MOCK_SCENARIOS)[number]["value"];

export interface RouteAccess {
  id: string;
  token: string;
}

export function storeRouteAccess({ id, token }: RouteAccess): void {
  window.sessionStorage.setItem(`noldaga.return-route.${id}`, token);
}

export function readRouteAccess(id?: string): RouteAccess | undefined {
  const url = new URL(window.location.href);
  const legacyToken = url.searchParams.get("token");
  if (legacyToken !== null) {
    url.searchParams.delete("token");
    window.history.replaceState(null, "", url);
  }

  if (!id) return undefined;
  if (legacyToken) {
    const access = { id, token: legacyToken };
    try {
      storeRouteAccess(access);
    } catch {
      // Legacy links still work when tab storage is unavailable.
    }
    return access;
  }

  try {
    const token = window.sessionStorage.getItem(`noldaga.return-route.${id}`);
    return token ? { id, token } : undefined;
  } catch {
    return undefined;
  }
}

export type RoutePoint = [lat: number, lng: number];

export interface RouteStop {
  id?: string | null;
  name: string;
  lat?: number | null;
  lng?: number | null;
}

export interface RouteLeg {
  mode: string;
  duration_min: number | null;
  line?: string | null;
  path?: RoutePoint[] | null;
  stops?: RouteStop[] | null;
}

export interface ElevatorStatus {
  station?: string | null;
  line?: string | null;
  role?: "board" | "transfer" | "alight";
  status?: "available" | "maintenance" | "none" | "unknown";
  exits?: string[] | null;
  maintenance_exits?: string[] | null;
}

export interface RouteCandidate {
  candidate_id: string;
  summary: string;
  duration_min: number | null;
  walk_m: number | null;
  walk_m_scope?: "whole_route" | "provided_segments_only" | null;
  transfers: number | null;
  fare_krw?: number | null;
  legs: RouteLeg[];
  accessible_status?: "verified" | "partially_verified" | "unverified" | "blocked";
  accessibility_score?: number | null;
  accessibility_reason?: string | null;
  elevator_status?: ElevatorStatus[] | null;
  unverified_segments?: { type: string; reason: string }[] | null;
  crowd_evidence?: { status?: string; score?: number | null; coverage?: number | null };
  crowd_evidence_v2?: CrowdEvidenceV2 | null;
  mode_evidence?: { bus_crowding?: BusCrowdingEvidence };
}

export interface BusCrowdingEvidence {
  status: string;
  source?: string;
  is_mock?: boolean;
  legs?: { leg_index: number; status: string; fetched_at?: string | null;
    reason?: string; vehicle_reference?: {
      status: string; scope?: "arrival_vehicle" | "route_running_vehicles";
      observed_vehicle_count?: number; crowding_vehicle_count?: number;
      distribution?: Record<string, number>; latest_observed_at?: string | null;
      matched_arrivals?: { arrival_order: number; crowding: string; observed_at: string }[];
    };
    arrivals?: { arrival_order: number; crowding: string }[] }[];
}

export interface TrafficIncidentReference {
  status: string;
  source: string;
  observed_at: string | null;
  items: { type: string; title: string; distance_m: number; start_at?: string | null;
    end_at?: string | null; impact: "nearby_unverified" }[];
}

export interface RoadTrafficObservation {
  status: string;
  source: string;
  link_budget_exceeded?: boolean;
  external_api_calls?: number;
  candidate_road_observations: {
    candidate_id: string;
    status: string;
    bus_distance_m: number | null;
    observed_distance_m: number;
    distance_coverage: number | null;
    bus_duration_min: number | null;
    observed_duration_min: number | null;
    time_coverage: number | null;
    legs: { status: string; reason?: string | null; interior_link_count: number;
      links: { speed_kmh: number | null; road_level: string | null; received_at: string | null }[] }[];
  }[];
}

export interface SubwayOnboardReference {
  source: string;
  status: "not_applicable" | "partial" | "unobserved";
  kind: "historical_30min_station_average";
  included_in_score: false;
  whole_route_observed: false;
  external_api_calls: 0;
  legs: { leg_index: number; status: string; reason?: string; value_pct: number | null;
    board_station?: string; alight_station?: string; direction?: string; day_kind?: string; time_slot?: string;
    whole_leg_observed: false }[];
}

export interface CrowdObservationV2 {
  area_id?: string | null;
  station_id?: string | null;
  role?: string | null;
  level?: string | null;
  source?: string | null;
  observed_at?: string | null;
  status?: string | null;
}

export interface CrowdAreaDiagnostic {
  area_id: string;
  walk_distance_m: number;
  walk_minutes: number;
  observed_walk_distance_m: number;
  observed_walk_minutes: number;
  station_target_points: number;
  station_fresh_points: number;
  station_scored_points: number;
  walk_status?: string | null;
  walk_loss_reason?: string | null;
  station_loss_points?: Record<string, number>;
}

export interface CrowdCandidateDiagnostic {
  candidate_id: string;
  provided_walk_distance_m?: number | null;
  provided_walk_minutes?: number | null;
  observed_walk_distance_m?: number | null;
  observed_walk_minutes?: number | null;
  P_distance_rate?: number | null;
  P_time_rate?: number | null;
  station_target_points?: number | null;
  station_fresh_points?: number | null;
  station_scored_points?: number | null;
  S_rate?: number | null;
  common_observed_area_codes?: string[];
  individual_observed_area_codes?: string[];
  areas?: CrowdAreaDiagnostic[];
  walk_loss_distance_m?: Record<string, number>;
  walk_loss_minutes?: Record<string, number>;
  station_loss_points?: Record<string, number>;
}

export interface CrowdCollectionDiagnostics {
  status?: string;
  common_observed_area_codes?: string[];
  candidate_area_observation?: CrowdCandidateDiagnostic[];
  coverage_gap?: { P_time_rate?: number | null; P_distance_rate?: number | null; S_rate?: number | null };
}

export interface CrowdEvidenceV2 {
  status?: string;
  score?: number | null;
  coverage_scope?: "whole_route" | "provided_walk_only" | null;
  first_access_walk_missing?: boolean;
  last_access_walk_missing?: boolean;
  components?: { P?: number | null; S?: number | null; R?: number | null; T?: number | null; F?: number | null };
  coverage?: { P_time?: number | null; P_distance?: number | null; S?: number | null };
  reasons?: string[];
  signals?: {
    P?: { status?: string; areas?: CrowdObservationV2[] };
    S?: { status?: string; points?: CrowdObservationV2[]; deduplicated_count?: number };
    R?: { status?: string; score?: number | null; included_in_score?: boolean };
  };
}

export interface RouteRecommendation {
  status: "available" | "insufficient";
  candidate_id: string | null;
  reason: string;
}

interface RouteEndpoint {
  name?: string | null;
  label?: string | null;
  lat?: number | null;
  lng?: number | null;
}

// A04/A05 leave response bodies untyped in the generated OpenAPI schema.
interface RouteResponse {
  route_request_id: string;
  notices?: string[];
}

export interface ReadyRoute extends RouteResponse {
  route_status: "ready";
  completed_valid_route: boolean;
  route_preference: RoutePreference;
  travel_mode: ReturnRouteRequest["travel_mode"];
  provider?: string | null;
  provider_tier?: string | null;
  origin: RouteEndpoint;
  destination: RouteEndpoint;
  route_candidates: RouteCandidate[];
  is_mock?: boolean;
  score_version?: string | null;
  crowd_comparison_status?: "compared" | "insufficient";
  crowd_comparison_reason?: string | null;
  crowd_evidence_kind?: "observed" | "synthetic" | "unknown" | string | null;
  recommended_candidate_id?: string | null;
  ranked_comparable_candidate_ids?: string[];
  comparison_scope?: "all_candidates" | "comparable_subset" | "none";
  excluded_candidates?: { candidate_id: string; reasons: string[] }[];
  crowd_collection_diagnostics?: CrowdCollectionDiagnostics;
  traffic_incidents_reference?: TrafficIncidentReference;
  road_traffic_observation?: RoadTrafficObservation;
  subway_onboard_reference?: SubwayOnboardReference;
  direction?: RouteDirection;
  route_recommendations?: Partial<Record<RoutePreference, RouteRecommendation>>;
}

interface PendingRoute extends RouteResponse {
  route_status: "queued" | "processing";
  retry_after_s?: number;
}

export interface FailedRoute extends RouteResponse {
  route_status: "unavailable" | "timed_out" | "rejected";
  error?: { message: string } | null;
}

export type RouteStatus = PendingRoute | ReadyRoute | FailedRoute;
type RouteSubmission = ReadyRoute | FailedRoute | (PendingRoute & { route_access_token: string });

export function submitReturnRoute(
  body: ReturnRouteRequest,
  scenario: MockScenario,
  signal: AbortSignal,
): Promise<RouteSubmission> {
  return submitRoute("return", body, scenario, signal);
}

export function submitRoute(
  direction: RouteDirection,
  body: ReturnRouteRequest,
  scenario: MockScenario,
  signal: AbortSignal,
): Promise<RouteSubmission> {
  let selectionToken: string | null = null;
  return apiPost<RouteSubmission>(`/routes/${direction}`, body, {
    headers: scenario ? { "X-Mock-Scenario": scenario } : undefined,
    signal,
    timeoutMs: 10_000,
    onResponse: (response) => { selectionToken = response.headers.get("X-Route-Access-Token"); },
  }).then((route) => {
    if (direction === "return" && route.route_status === "ready" && selectionToken) {
      try { storeRouteAccess({ id: route.route_request_id, token: selectionToken }); } catch { /* Storage is optional. */ }
    }
    return route;
  });
}

export function getReturnRoute(access: RouteAccess, signal: AbortSignal): Promise<RouteStatus> {
  return getRoute("return", access, signal);
}

export function getRoute(direction: RouteDirection, access: RouteAccess, signal: AbortSignal): Promise<RouteStatus> {
  return apiGet<RouteStatus>(`/routes/${direction}/${encodeURIComponent(access.id)}`, {
    headers: { "X-Route-Access-Token": access.token },
    signal,
    timeoutMs: 10_000,
    skipAuthRefresh: true,
  });
}

export function getSelectedReturnRoute(access: RouteAccess, candidateId: string, signal: AbortSignal): Promise<ReadyRoute> {
  return apiGet<ReadyRoute>(`/routes/return/${encodeURIComponent(access.id)}`, {
    headers: { "X-Route-Access-Token": access.token },
    query: { candidate_id: candidateId },
    signal,
    timeoutMs: 20_000,
    skipAuthRefresh: true,
  });
}
