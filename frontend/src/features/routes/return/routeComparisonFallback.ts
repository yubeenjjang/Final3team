import type { ReadyRoute, RouteCandidate, RoutePreference, RouteRecommendation } from "./api";

const INSUFFICIENT: Record<RoutePreference, string> = {
  fastest: "소요시간 정보가 없어 비교할 수 없어요.",
  min_walk: "도보 거리 정보가 없어 비교할 수 없어요.",
  fewest_transfers: "환승 횟수 정보가 없어 비교할 수 없어요.",
  less_crowded: "혼잡 비교 근거가 부족해 준비 중이에요.",
  accessible: "이동 편의 정보를 확인할 수 없어 추천을 보류했어요.",
};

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
  if (server) return server;

  const candidates = route.route_candidates.slice(0, 3);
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
    case "less_crowded": {
      if (route.crowd_comparison_status !== "compared") break;
      const comparable = candidates.filter((item) => item.crowd_evidence?.status === "comparable" && item.crowd_evidence.score != null);
      candidate = comparable.sort((left, right) =>
        (right.crowd_evidence?.score ?? 0) - (left.crowd_evidence?.score ?? 0) || value(left, "duration_min") - value(right, "duration_min"))[0];
      reason = "확인된 구간의 혼잡 정보를 비교했어요.";
      break;
    }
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
