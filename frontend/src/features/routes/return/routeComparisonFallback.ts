import type { ReadyRoute, RouteCandidate, RoutePreference, RouteRecommendation } from "./api";

const INSUFFICIENT: Record<RoutePreference, string> = {
  fastest: "소요시간 정보가 없어 비교할 수 없어요.",
  min_walk: "도보 거리 정보가 없어 비교할 수 없어요.",
  fewest_transfers: "환승 횟수 정보가 없어 비교할 수 없어요.",
  less_crowded: "현재 혼잡 정보가 충분하지 않아 혼잡이 적은 경로를 추천하기 어려워요.",
  accessible: "이동 편의 정보를 확인할 수 없어 추천을 보류했어요.",
};

const NEARBY_HOLD_REASON = new Map([
  ["conflicting_auxiliary_evidence", "주변 인파와 지하철 혼잡 정보가 서로 달라 추천하기 어려워요."],
  ["all_congested", "혼잡도를 확인한 비교 경로가 모두 혼잡해요."],
  ["insufficient_observed_facilities", "혼잡도를 비교할 수 있는 서로 다른 승하차 시설이 부족해요."],
  ["same_area", "확인된 승하차 시설의 관측 구역이 겹쳐 혼잡도를 비교하기 어려워요."],
]);

export function crowdUnavailableReason(reason?: string | null): string {
  switch (reason) {
    case "missing_access_walk":
      return "출발·도착 도보 구간 정보가 없어 혼잡이 적은 경로를 비교하기 어려워요.";
    case "insufficient_walk_observation":
    case "insufficient_station_observation":
      return "현재 신선한 보행·역 주변 혼잡 관측 정보가 부족해 추천하기 어려워요.";
    case "coverage_gap":
      return "경로별 혼잡 관측 범위가 달라 추천하기 어려워요. 확인된 구간의 정보는 경로별로 볼 수 있어요.";
    case "fewer_than_two_comparable_candidates":
      return "비교 가능한 경로가 2개 미만이에요. 확인된 구간의 정보는 경로별로 볼 수 있어요.";
    case "different_access_walk_coverage":
      return "경로마다 첫·끝 도보 정보의 범위가 달라 혼잡 비교를 보류했어요.";
    case "insufficient_sync_time":
    case "population_collection_timeout":
      return "혼잡 정보 조회 시간이 부족해 기본 경로를 보여드려요.";
    case "population_area_budget_exceeded":
      return "확인할 구역이 많아 혼잡 비교를 보류했어요. 기본 경로를 이용할 수 있어요.";
    case "different_mode_composition":
      return "연결된 교통수단 구성이 달라 같은 기준으로 혼잡을 비교하기 어려워요.";
    case "unverified_evidence_origin":
    case "synthetic_evidence_claimed_as_observed":
      return "실시간 관측 근거를 확인할 수 없어 추천을 보류했어요.";
    default:
      return INSUFFICIENT.less_crowded;
  }
}

export function crowdExclusionReason(reason: string): string {
  switch (reason) {
    case "insufficient_walk_observation": return "보행 관측 부족";
    case "insufficient_station_observation": return "역 주변 관측 부족";
    case "excessive_detour": return "우회 제한 초과";
    case "unsupported_mode_composition": return "비교 대상 교통수단 구성 아님";
    case "unobserved_mode_excluded": return "이동수단 혼잡 미관측";
    case "road_score_unverified": return "도로 혼잡 근거 미확인";
    case "unknown_walk_coverage": return "전체 보행 범위 불명";
    case "population_collection_timeout": return "혼잡 조회 시간 초과";
    case "population_collection_failed": return "혼잡 조회 실패";
    case "population_area_budget_exceeded": return "관측 구역 예산 초과";
    case "coverage_gap": return "후보 간 관측률 차이 초과";
    case "different_access_walk_coverage": return "접근 도보 범위 불일치";
    default: return "비교 근거 부족";
  }
}

function value(candidate: RouteCandidate, field: "duration_min" | "walk_m" | "transfers"): number {
  return candidate[field] ?? Number.POSITIVE_INFINITY;
}

function bestBy(candidates: RouteCandidate[], ...fields: ("duration_min" | "walk_m" | "transfers")[]): RouteCandidate | undefined {
  const eligible = candidates.filter((candidate) => candidate[fields[0]] != null);
  return eligible.sort((left, right) => {
    for (const field of fields) {
      const difference = value(left, field) - value(right, field);
      if (difference < 0 || difference > 0) return difference;
    }
    return 0;
  })[0];
}

export function crowdDecisionCandidate(route: ReadyRoute): RouteCandidate | undefined {
  const decision = route.crowd_decision;
  if (route.is_mock || decision?.is_mock || decision?.schema_version !== "crowd-d-v1" ||
      decision.selection_status !== "selected") return undefined;
  const mode = decision.crowd_recommendation_mode;
  if (mode !== "live_observed_advantage" && mode !== "historical_subway_conditional" &&
      mode !== "live_parity_fastest_fallback") return undefined;
  if (mode === "live_parity_fastest_fallback" && decision.fastest_candidate_id != null &&
      decision.fastest_candidate_id !== decision.selected_candidate_id) return undefined;
  return route.route_candidates.find((candidate) => candidate.candidate_id === decision.selected_candidate_id);
}

export function buildCrowdDecisionSummary(
  decision: NonNullable<ReadyRoute["crowd_decision"]>,
  candidates: RouteCandidate[],
  selected?: RouteCandidate,
  isMock = false,
): string {
  const indexOf = (cid: string | null | undefined) => {
    if (!cid) return -1;
    const idx = candidates.findIndex((c) => c.candidate_id === cid);
    return idx >= 0 ? idx + 1 : -1;
  };
  const selectedNum = indexOf(selected?.candidate_id);
  const mode = decision.crowd_recommendation_mode;

  if (isMock || decision.is_mock) {
    return "모의(mock) 경로 응답에서는 혼잡 적음 추천을 제공하지 않아요. 일반 경로 탐색과 선택은 그대로 이용할 수 있어요.";
  }
  if (mode === "live_observed_advantage" && selectedNum > 0) {
    return `${selectedNum}번 경로는 실시간 관측 구간 비교에서 혼잡이 상대적으로 적어요. (전체 경로의 혼잡 우위는 아닙니다.)`;
  }
  if (mode === "historical_subway_conditional" && selectedNum > 0) {
    return `${selectedNum}번 경로는 과거 지하철 통계 기준 조건부 우위예요. 실시간 열차 혼잡이나 전체 경로 우위는 아닙니다.`;
  }
  if (mode === "live_parity_fastest_fallback" && selectedNum > 0) {
    return `실시간 관측 구간의 혼잡도가 동률(여유·보통)이어서 가장 빠른 ${selectedNum}번 경로를 안내해요.`;
  }
  if (decision.schema_version === "crowd-d-v1" && mode === "tradeoff_alternatives" && decision.selection_status === "tradeoff_alternatives") {
    const alts = (decision.pareto_alternatives ?? [])
      .map((alt) => {
        const num = indexOf(alt.candidate_id);
        return num > 0 ? `${num}번` : null;
      })
      .filter((v): v is string => Boolean(v));
    return new Set(alts).size > 1
      ? `혼잡 근거가 상충해 단일 순위 대신 대안을 병렬 안내해요: ${alts.join(" / ")}.`
      : "혼잡 근거가 상충해 단일 혼잡 적음 추천을 보류했어요.";
  }
  return "현재 비교 가능한 혼잡 근거가 부족해 혼잡 적음 추천을 보류했어요.";
}

export function recommendationForRoute(route: ReadyRoute, preference: RoutePreference): RouteRecommendation {
  const server = route.route_recommendations?.[preference];
  if (preference === "less_crowded") {
    const nearby = route.nearby_crowd_decision;
    if (nearby) {
      const candidateId =
        server?.status === "available" && server.candidate_id
          ? server.candidate_id
          : nearby.status === "recommended" && nearby.recommended_candidate_id
            ? nearby.recommended_candidate_id
            : null;
      const valid =
        !route.is_mock &&
        Boolean(candidateId) &&
        route.route_candidates.some((c) => c.candidate_id === candidateId) &&
        (nearby.crowd_advantage === true || nearby.reason === "same_level_shorter_route") &&
        (server?.status === "available" || nearby.status === "recommended");
      if (valid && candidateId) {
        const evalItem = nearby.evaluations?.find((e) => e.candidate_id === candidateId);
        const badge = evalItem?.area_name && evalItem?.level ? ` (${evalItem.area_name} · ${evalItem.level})` : "";
        const baseReason =
          server?.reason ||
          (nearby.selection_basis === "historical_sdot_facility_point"
            ? "서울시 S-DoT 과거 센서 자료에서 시설 인근 지점의 같은 요일·시간대 상대 인파 증가가 낮아요. 현재 인파나 전체 도보 구간의 여유는 아니에요."
            : nearby.selection_basis === "historical_subway_onboard"
              ? "서울교통공사 과거 차내 혼잡 자료에서 호선·방향·승차 시간대 노출이 낮아요. 시설 주변 인파는 아니에요."
              : null) ||
          (nearby.reason === "same_level_shorter_route"
            ? "축제 주변 혼잡 우위는 없고, 같은 등급에서 전체 소요 시간이 짧은 경로예요."
            : "축제 주변 승하차 시설의 관측 구역 중 혼잡 등급이 더 낮은 경로예요.");
        const scopedReason = nearby.historical_notice
          ? server?.reason ? baseReason : `${baseReason} ${nearby.historical_notice}`
          : nearby.evidence_conflict === "historical_onboard_prefers_other_route"
          ? `${baseReason} 지하철 과거 차내 혼잡은 다른 경로가 더 낮지만 축제 주변 센서 지점을 우선했어요.`
          : baseReason;
        const reason = badge && !scopedReason.includes(evalItem!.level!) ? `${scopedReason}${badge}` : scopedReason;
        return { status: "available", candidate_id: candidateId, reason };
      }
      const evals = nearby.evaluations ?? [];
      const detourOnly = evals.length > 0 && evals.every((e) => e.reason === "detour_exceeded");
      const hasQuieterDetour = evals.some(
        (e) => e.reason === "detour_exceeded" && (e.level === "여유" || e.level === "보통"),
      );
      const withholdReason =
        server?.reason ||
        NEARBY_HOLD_REASON.get(nearby.reason ?? "") ||
        (nearby.status === "tied" || nearby.reason === "same_level_shorter_route" || nearby.reason === "same_level_same_duration"
            ? "혼잡도 차이가 크지 않아요."
            : nearby.reason === "insufficient_connected_facilities"
              ? hasQuieterDetour
                ? "혼잡도가 낮은 경로가 있지만 이동 시간이 길어 추천하기 어려워요."
                : detourOnly
                  ? "우회 시간 조건(15분·30% 이내)을 충족하는 비교 경로가 없어요."
                  : "실제로 도보·대중교통이 연결된 비교 경로가 부족해요."
              : nearby.reason && [
                  "insufficient_areas",
                  "no_nearby_facilities", "unsupported_region", "real_provider_unavailable",
                  "nearby_timeout", "nearby_lookup_failed", "insufficient_sync_time", "decision_expired",
                ].includes(nearby.reason)
                ? "주변 실시간 혼잡 관측 정보가 부족해 비교하기 어려워요."
                : !nearby.reason && nearby.mostly_congested === true
                  ? "주변이 대부분 혼잡해요."
                  : "혼잡 정보를 확인하기 어려워요.");
      return { status: "insufficient", candidate_id: null,
        reason: !server?.reason && nearby.historical_notice
          ? `${withholdReason} ${nearby.historical_notice}` : withholdReason };
    }
    const crowdDecision = route.crowd_decision;
    if (crowdDecision) {
      const selected = crowdDecisionCandidate(route);
      const summary = buildCrowdDecisionSummary(crowdDecision, route.route_candidates, selected, route.is_mock);
      if (selected) {
        return { status: "available", candidate_id: selected.candidate_id, reason: summary };
      }
      return { status: "insufficient", candidate_id: null, reason: summary };
    }
    const decision = route.observation_decision;
    if (decision) {
      if (!route.is_mock && decision.scope === "observed_segments" && decision.candidate_id &&
          route.route_candidates.some(c => c.candidate_id === decision.candidate_id)) {
        return {status: "available", candidate_id: decision.candidate_id, reason: decision.message};
      }
      return {status: "insufficient", candidate_id: null, reason: route.is_mock || decision.scope === "observed_segments"
        ? INSUFFICIENT.less_crowded : decision.message};
    }
    const reason = crowdUnavailableReason(route.crowd_comparison_reason);
    return { status: "insufficient", candidate_id: null, reason };
  }
  if (server) return server;

  const candidates = route.route_candidates;
  let candidate: RouteCandidate | undefined;
  let reason = "제공된 경로 후보를 비교했어요.";
  switch (preference) {
    case "fastest":
      candidate = bestBy(candidates, "duration_min", "transfers", "walk_m");
      break;
    case "min_walk":
      candidate = bestBy(candidates, "walk_m", "duration_min", "transfers");
      reason = "제공된 후보 중 도보 거리가 가장 짧아요.";
      break;
    case "fewest_transfers":
      candidate = bestBy(candidates, "transfers", "duration_min", "walk_m");
      reason = "제공된 후보 중 환승 횟수가 가장 적어요.";
      break;
    case "accessible": {
      const rank = { verified: 0, partially_verified: 1 } as const;
      const eligible = candidates.filter((item) => item.accessible_status === "verified" || item.accessible_status === "partially_verified");
      candidate = eligible.sort((left, right) =>
        rank[left.accessible_status as keyof typeof rank] - rank[right.accessible_status as keyof typeof rank]
        || (right.accessibility_score ?? -1) - (left.accessibility_score ?? -1)
        || value(left, "transfers") - value(right, "transfers")
        || value(left, "walk_m") - value(right, "walk_m")
        || value(left, "duration_min") - value(right, "duration_min"))[0];
      reason = candidate?.accessibility_reason || "확인된 이동 편의 정보를 비교했어요.";
      break;
    }
  }

  return candidate
    ? { status: "available", candidate_id: candidate.candidate_id, reason }
    : { status: "insufficient", candidate_id: null, reason: INSUFFICIENT[preference] };
}
