import type { ReadyRoute, RouteCandidate, RoutePreference, RouteRecommendation } from "./api";

const INSUFFICIENT: Record<RoutePreference, string> = {
  fastest: "소요시간 정보가 없어 비교할 수 없어요.",
  min_walk: "도보 거리 정보가 없어 비교할 수 없어요.",
  fewest_transfers: "환승 횟수 정보가 없어 비교할 수 없어요.",
  less_crowded: "현재 혼잡 정보가 충분하지 않아 혼잡이 적은 경로를 추천하기 어려워요.",
  accessible: "이동 편의 정보를 확인할 수 없어 추천을 보류했어요.",
};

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

export function recommendationForRoute(route: ReadyRoute, preference: RoutePreference): RouteRecommendation {
  const server = route.route_recommendations?.[preference];
  if (preference === "less_crowded") {
    const reason = crowdUnavailableReason(route.crowd_comparison_reason);
    if (route.score_version === "crowd-v2") {
      const id = route.recommended_candidate_id;
      const candidate = route.route_candidates.slice(0, 3).find((item) => item.candidate_id === id);
      if (route.is_mock || route.crowd_evidence_kind !== "observed"
          || route.crowd_comparison_status !== "compared" || !candidate
          || server?.status !== "available" || server.candidate_id !== id
          || candidate.crowd_evidence_v2?.status !== "comparable"
          || !Number.isFinite(candidate.crowd_evidence_v2.score)) {
        return { status: "insufficient", candidate_id: null, reason };
      }
      const comparedCount = route.ranked_comparable_candidate_ids?.length ?? route.route_candidates.length;
      const scope = route.comparison_scope ?? (comparedCount < route.route_candidates.length ? "comparable_subset" : "all_candidates");
      const scopeText = scope === "comparable_subset"
        ? `전체 ${route.route_candidates.length}개 중 비교 가능한 ${comparedCount}개 후보에서만 추천했어요.`
        : `전체 ${route.route_candidates.length}개 후보를 비교한 추천이에요.`;
      return { status: "available", candidate_id: id!, reason: `${server.reason} ${scopeText}` };
    }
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
