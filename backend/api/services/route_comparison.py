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

    # A missing worker-local decision on replay cannot be replaced by a v2 score.
    nearby = body.get("nearby_crowd_decision")
    if isinstance(nearby, dict):
        from api.services.route_nearby_crowd import recheck_freshness
        nearby = recheck_freshness(nearby)
        body = {**body, "nearby_crowd_decision": nearby}
    if "nearby_crowd_decision" in body or (
            body.get("direction") in ("visit", "return") and body.get("coverage")
            and not body.get("is_mock")):
        decision = nearby if isinstance(nearby, dict) else {}
        selected = decision.get("recommended_candidate_id")
        valid = (not body.get("is_mock") and decision.get("status") == "recommended"
                 and (decision.get("crowd_advantage") is True
                      or decision.get("reason") == "same_level_shorter_route")
                 and isinstance(selected, str)
                 and any(item.get("candidate_id") == selected for item in candidates))
        if valid:
            basis = decision.get("selection_basis") or decision.get("reason")
            winner = next((row for row in decision.get("evaluations", [])
                           if row.get("candidate_id") == selected), {})
            reason_text = (
                "같은 혼잡 등급에서 전체 소요 시간이 가장 짧은 경로예요."
                if decision.get("reason") == "same_level_shorter_route"
                else "축제 주변 공식 관측 구역이 '여유' 등급인 경로예요."
                if winner.get("level") == "여유"
                else "서울시 S-DoT 과거 센서 자료에서 시설 인근 지점의 같은 요일·시간대 상대 인파 증가가 낮은 경로예요. 현재 인파나 전체 도보 구간의 여유를 뜻하지 않아요."
                if basis == "historical_sdot_facility_point"
                else "서울교통공사 과거 차내 혼잡 자료에서 해당 호선·방향·승차 시간대의 노출이 낮은 경로예요. 시설 주변 인파를 뜻하지 않아요."
                if basis == "historical_subway_onboard"
                else "공식 혼잡 구역을 피해서 이동하는 경로예요."
                if basis == "crowd_zone_avoidance"
                else "축제 주변 혼잡 우위는 없고, 같은 등급에서 전체 소요 시간이 짧은 경로예요."
                if decision.get("reason") == "same_level_shorter_route"
                else "축제 주변 승하차 시설의 관측 구역 중 혼잡 등급이 더 낮은 경로예요."
            )
            if decision.get("historical_notice"):
                reason_text += " " + decision["historical_notice"]
            elif decision.get("evidence_conflict") == "historical_onboard_prefers_other_route":
                reason_text += " 지하철 과거 차내 혼잡은 다른 경로가 더 낮지만, 축제 주변 센서 지점의 인파 변화를 우선했어요."
            recommendations["less_crowded"] = {
                "candidate_id": selected, "status": "available",
                "crowd_advantage": decision.get("crowd_advantage") is True,
                "selection_basis": decision.get("selection_basis"),
                "reason": reason_text,
            }
        else:
            evals = decision.get("evaluations") or []
            detour_only = bool(evals) and all(
                e.get("reason") == "detour_exceeded" for e in evals if isinstance(e, dict)
            )
            has_quieter_detour = any(
                isinstance(e, dict) and e.get("reason") == "detour_exceeded" and e.get("level") in ("여유", "보통")
                for e in evals
            )
            reason_code = decision.get("reason")
            message = (
                "주변 인파와 지하철 혼잡 정보가 서로 달라 추천하기 어려워요."
                if reason_code == "conflicting_auxiliary_evidence"
                else "혼잡도를 확인한 비교 경로가 모두 혼잡해요."
                if reason_code == "all_congested"
                else "혼잡도를 비교할 수 있는 서로 다른 승하차 시설이 부족해요."
                if reason_code == "insufficient_observed_facilities"
                else "확인된 승하차 시설의 관측 구역이 겹쳐 혼잡도를 비교하기 어려워요."
                if reason_code == "same_area"
                else "혼잡도 차이가 크지 않아요."
                if decision.get("status") == "tied" or reason_code in ("same_level_shorter_route", "same_level_same_duration")
                else "혼잡도가 낮은 경로가 있지만 이동 시간이 길어 추천하기 어려워요."
                if reason_code == "insufficient_connected_facilities" and has_quieter_detour
                else "우회 시간 조건(15분·30% 이내)을 충족하는 비교 경로가 없어요."
                if reason_code == "insufficient_connected_facilities" and detour_only
                else "실제로 도보·대중교통이 연결된 비교 경로가 부족해요."
                if reason_code == "insufficient_connected_facilities"
                else "주변 실시간 혼잡 관측 정보가 부족해 비교하기 어려워요."
                if reason_code in (
                    "insufficient_areas",
                    "no_nearby_facilities", "unsupported_region", "real_provider_unavailable",
                    "nearby_timeout", "nearby_lookup_failed", "insufficient_sync_time", "decision_expired",
                )
                else "주변이 대부분 혼잡해요."
                if not reason_code and decision.get("mostly_congested") is True
                else "혼잡 정보를 확인하기 어려워요."
            )
            recommendations["less_crowded"] = {
                "candidate_id": None, "status": "insufficient", "reason": message,
            }
            if decision.get("historical_notice"):
                recommendations["less_crowded"]["reason"] += " " + decision["historical_notice"]
        return {**body, "recommended_candidate_id": selected if valid else None,
                "route_recommendations": recommendations}

    # Preserve already-stored legacy observation_decision on read-only replay
    # without executing v2 crowd enrichment.
    decision = body.get("observation_decision")
    candidate_ids = {candidate.get("candidate_id") for candidate in candidates}
    valid_proposal = (body.get("is_mock") is not True and isinstance(decision, dict)
                      and decision.get("scope") == "observed_segments"
                      and isinstance(decision.get("candidate_id"), str)
                      and decision["candidate_id"] in candidate_ids)
    if isinstance(decision, dict) and decision.get("candidate_id") is not None and not valid_proposal:
        decision = {**decision, "scope": "withheld", "candidate_id": None,
                    "message": "추천 후보의 관측 판정을 확인할 수 없어 추천을 보류했어요."}
    if valid_proposal:
        recommendations["less_crowded"] = {"candidate_id": decision["candidate_id"],
            "status": "available", "reason": decision.get("message") or "관측 구간 기준으로 제안해요."}
    else:
        reason = (decision.get("message") if isinstance(decision, dict) else None)
        recommendations["less_crowded"] = {"status": "insufficient", "candidate_id": None,
            "reason": reason or _CROWD_INSUFFICIENT_REASONS.get(
                body.get("crowd_comparison_reason"), "축제 주변 혼잡을 비교할 근거가 부족해 추천을 보류했어요.")}

    return {**body, **({"observation_decision": decision} if isinstance(decision, dict) else {}),
            "recommended_candidate_id": decision["candidate_id"] if valid_proposal else None,
            "route_recommendations": recommendations}
