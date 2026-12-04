"""Choose five views of one provider result without making more route requests."""

from typing import Any
from math import inf

from api.services.metro_accessibility import rank_accessible_candidates
from api.services.route_crowding import enrich_route_response

PREFERENCES = ("fastest", "min_walk", "fewest_transfers", "less_crowded", "accessible")

_CROWD_INSUFFICIENT_REASONS = {
    "fewer_than_two_comparable_candidates": "비교 가능한 경로가 2개 미만이에요. 확인된 구간의 혼잡 정보는 경로별로 볼 수 있어요.",
    "coverage_gap": "경로별 혼잡 관측 범위가 달라 추천을 보류했어요. 확인된 구간의 정보는 경로별로 볼 수 있어요.",
    "different_access_walk_coverage": "경로마다 첫·끝 도보 정보의 범위가 달라 혼잡 비교를 보류했어요.",
    "population_collection_timeout": "혼잡 정보 조회 시간이 부족해 추천을 보류했어요.",
    "insufficient_sync_time": "혼잡 정보 조회 시간이 부족해 추천을 보류했어요.",
}


async def attach_recommendations(body: dict[str, Any]) -> dict[str, Any]:
    if body.get("route_status") != "ready":
        return body
    candidates = body.get("route_candidates")
    if not isinstance(candidates, list):
        return body

    def best(*fields: str) -> dict[str, Any] | None:
        eligible = [candidate for candidate in candidates if isinstance(candidate.get(fields[0]), (int, float))]
        return min(eligible, key=lambda candidate: tuple(
            candidate[field] if isinstance(candidate.get(field), (int, float)) else inf for field in fields
        )) if eligible else None

    recommendations: dict[str, dict[str, Any]] = {}

    def available(preference: str, candidate: dict[str, Any] | None, reason: str) -> None:
        recommendations[preference] = (
            {"status": "available", "candidate_id": candidate["candidate_id"], "reason": reason}
            if candidate is not None else {"status": "insufficient", "candidate_id": None, "reason": "비교할 경로 정보가 부족해요."}
        )

    available("fastest", best("duration_min", "transfers", "walk_m"), "소요 시간이 가장 짧은 후보예요.")
    least_walk = best("walk_m", "duration_min", "transfers")
    if least_walk and body.get("provider") == "kakao":
        walk_reason = "카카오가 제공한 도보 구간의 합계가 가장 짧아요. 첫·끝 도보는 포함되지 않아요."
    elif least_walk and least_walk.get("walk_m_scope") == "provided_segments_only":
        walk_reason = "제공된 도보 구간의 거리가 가장 짧아요. 첫·끝 도보는 포함되지 않을 수 있어요."
    else:
        walk_reason = "도보 거리가 가장 짧은 후보예요."
    available("min_walk", least_walk, walk_reason)
    available("fewest_transfers", best("transfers", "duration_min", "walk_m"), "환승 횟수가 가장 적은 후보예요.")

    accessible = rank_accessible_candidates(candidates)
    verified = next((candidate for candidate in accessible if candidate.get("accessible_status") in
                     ("verified", "partially_verified")), None)
    access_reason = str(verified.get("accessibility_reason") or "확인된 이동 편의 정보와 도보·환승 정보를 비교했어요.") if verified else ""
    available("accessible", verified, access_reason)
    if verified is None:
        recommendations["accessible"] = {
            "status": "insufficient", "candidate_id": None,
            "reason": "이동 편의 정보를 확인할 수 없어 추천을 보류했어요.",
        }

    # Crowd observations are optional and must never be replaced by a guessed score.
    if body.get("is_mock"):
        crowded = None
    elif body.get("crowd_comparison_status"):
        crowded = body
    else:
        crowded = await enrich_route_response({**body, "route_preference": "less_crowded"})
    if crowded and crowded.get("score_version") == "crowd-v2":
        recommended = crowded.get("recommended_candidate_id")
        if crowded.get("crowd_comparison_status") == "compared" and isinstance(recommended, str):
            selected = next((candidate for candidate in candidates if candidate.get("candidate_id") == recommended), {})
            partial = (selected.get("crowd_evidence_v2") or {}).get("coverage_scope") == "provided_walk_only"
            recommendations["less_crowded"] = {
                "status": "available", "candidate_id": recommended,
                "reason": ("제공된 보행·역 주변 인구 관측 구간을 비교했어요. 첫·끝 도보는 공급원이 제공하지 않아 점수에서 제외했어요."
                           if partial else "확인된 보행·역 주변 인구 혼잡 근거를 비교했어요. 제공되지 않은 구간은 포함되지 않아요."),
            }
        else:
            recommendations["less_crowded"] = {
                "status": "insufficient", "candidate_id": None,
                "reason": _CROWD_INSUFFICIENT_REASONS.get(
                    crowded.get("crowd_comparison_reason"), "현재 신선한 혼잡 관측 근거가 부족해 추천을 보류했어요."
                ),
            }
    elif crowded and crowded.get("crowd_comparison_status") == "compared":
        comparable = next((candidate for candidate in crowded["route_candidates"]
                           if candidate.get("crowd_evidence", {}).get("status") == "comparable"), None)
        coverage = comparable.get("crowd_evidence", {}).get("coverage") if comparable else None
        reason = (f"확인된 구간의 혼잡 정보를 비교했어요. 확인 범위 {round(coverage * 100)}%."
                  if isinstance(coverage, (int, float)) else "확인된 구간의 혼잡 정보를 비교했어요.")
        available("less_crowded", comparable, reason)
    else:
        recommendations["less_crowded"] = {
            "status": "insufficient", "candidate_id": None,
            "reason": "혼잡 비교 근거가 부족해 준비 중이에요.",
        }

    return {**body, "route_recommendations": recommendations}
