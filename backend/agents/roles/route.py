"""Minimal Route Agent: interpret A04/A05 metadata without retaining route bodies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping


def crowd_decision_notice(data: Mapping[str, Any], *, is_mock: bool = False) -> str:
    """Describe the server decision using only candidate order and bounded metadata."""
    nearby = data.get("nearby_crowd_decision")
    if isinstance(nearby, Mapping):
        if is_mock or data.get("is_mock") is True:
            return "모의 경로에서는 혼잡 적음 추천을 제공하지 않습니다."
        numbers = {
            candidate["candidate_id"]: index
            for index, candidate in enumerate(data.get("route_candidates") or [], start=1)
            if isinstance(candidate, Mapping) and isinstance(candidate.get("candidate_id"), str)
        }
        cid = nearby.get("recommended_candidate_id")
        number = numbers.get(cid) if isinstance(cid, str) else None
        if nearby.get("status") == "recommended" and number:
            basis = nearby.get("selection_basis") or nearby.get("reason")
            winner = next((row for row in nearby.get("evaluations", [])
                           if isinstance(row, Mapping) and row.get("candidate_id") == cid), {})
            notice = nearby.get("historical_notice")
            extra = f" {notice}" if isinstance(notice, str) and notice else ""
            if basis == "duration_tiebreak" or nearby.get("reason") == "same_level_shorter_route":
                return f"같은 혼잡 등급에서 {number}번 경로의 전체 소요 시간이 가장 짧아요.{extra}"
            if winner.get("level") == "여유":
                return f"여유: {number}번 경로는 축제 주변 공식 관측 구역이 '여유' 등급입니다.{extra}"
            if basis == "historical_sdot_facility_point":
                conflict = (" 지하철 과거 차내 혼잡은 다른 경로가 더 낮지만 축제 주변 센서 지점을 우선했습니다."
                            if not extra and nearby.get("evidence_conflict") == "historical_onboard_prefers_other_route" else "")
                return f"예상 보행 인파: {number}번 경로는 서울시 S-DoT 과거 자료에서 시설 인근 센서의 같은 요일·시간대 상대 인파 증가가 낮습니다. 현재 인파나 전체 도보 구간의 여유는 아닙니다.{extra}{conflict}"
            if basis == "historical_subway_onboard":
                return f"예상 차내 혼잡: {number}번 경로는 서울교통공사 과거 호선·방향·승차 시간대 차내 혼잡 노출이 낮습니다. 시설 주변 인파는 아닙니다.{extra}"
            if basis == "crowd_zone_avoidance":
                return f"혼잡 구역 회피: {number}번 경로는 공식 혼잡 구역을 피해 이동합니다."
            if nearby.get("crowd_advantage") is True:
                return f"혼잡 적음: {number}번 경로가 축제 주변 관측 구역 기준으로 상대적으로 덜 붐빕니다.{extra}"
            return "혼잡도 차이가 크지 않아요."
        if nearby.get("mostly_congested") is True or nearby.get("reason") == "all_congested":
            return "주변이 대부분 혼잡해요."
        if nearby.get("reason") == "conflicting_auxiliary_evidence":
            return "추천 보류: S-DoT 시설 인근 인파와 지하철 차내 혼잡 근거가 서로 다른 경로를 가리킵니다."
        if nearby.get("status") == "tied" or nearby.get("reason") == "same_level_shorter_route":
            return "혼잡도 차이가 크지 않아요."
        reason = nearby.get("reason")
        diagnostics = nearby.get("diagnostics")
        diagnostics = diagnostics if isinstance(diagnostics, Mapping) else {}
        stage = diagnostics.get("stage")
        stage = stage if isinstance(stage, str) else None
        if stage == "live_area_preload":
            return "공식 실시간 혼잡 관측 구역을 준비하지 못해 추천을 보류했어요."
        if reason in ("nearby_timeout", "insufficient_sync_time"):
            stages = {"semaphore": "혼잡 판정 대기", "bis_catalog": "버스 정류장 자료 준비",
                      "discovery": "주변 시설 탐색", "mapping": "시설의 관측 구역 연결",
                      "citydata": "실시간 지역 인파 확인", "walk": "축제 측 도보 연결 검증",
                      "supplement": "추가 경로 연결 검증"}
            label = stages.get(stage)
            return (f"{label} 시간이 부족해 추천을 보류했어요." if label else
                    "경로 응답 시간 안에 혼잡 판단을 완료하지 못했어요.")
        if reason == "insufficient_connected_facilities":
            names = {"target_facility_unidentified": "실제 승하차 시설 미식별",
                     "target_facility_mismatch": "목표와 실제 승하차 시설 불일치",
                     "full_route_unverified": "전체 경로 연결 미확인",
                     "facility_endpoint_mismatch": "시설과 경로 끝점 불일치",
                     "detour_exceeded": "우회 시간 초과"}
            attempts = diagnostics.get("supplement_attempts")
            attempts = attempts if isinstance(attempts, list) else []
            details = list(dict.fromkeys(names[a["reason"]] for a in attempts
                           if isinstance(a, Mapping) and isinstance(a.get("reason"), str)
                           and a["reason"] in names))
            if details:
                return "연결이 확인된 비교 경로가 부족해요. 확인 사유: " + ", ".join(details) + "."
        return "혼잡 정보를 확인하기 어려워요."

    decision = data.get("crowd_decision")
    if not isinstance(decision, Mapping) or decision.get("schema_version") != "crowd-d-v1":
        return ""

    if is_mock or data.get("is_mock") is True or decision.get("is_mock") is True:
        return "모의 경로에서는 혼잡 적음 추천을 제공하지 않습니다."

    numbers = {
        candidate["candidate_id"]: index
        for index, candidate in enumerate(data.get("route_candidates") or [], start=1)
        if isinstance(candidate, Mapping) and isinstance(candidate.get("candidate_id"), str)
    }
    mode = decision.get("crowd_recommendation_mode")
    cid = decision.get("selected_candidate_id")
    number = numbers.get(cid) if isinstance(cid, str) else None
    status = decision.get("selection_status")
    notice = "현재 비교 가능한 혼잡 근거가 부족해 혼잡 적음 추천을 보류했습니다."
    if status == "selected" and number:
        if mode == "live_observed_advantage":
            notice = f"실시간 관측 구간 비교에서 {number}번 경로가 상대적으로 혼잡이 적습니다. 전체 경로의 혼잡 우위는 아닙니다."
        elif mode == "historical_subway_conditional":
            notice = f"과거 지하철 통계 기준 {number}번 경로가 조건부 우위입니다. 현재 열차나 전체 경로 혼잡 추천은 아닙니다."
        elif mode == "live_parity_fastest_fallback" and decision.get("fastest_candidate_id") in (None, cid):
            notice = f"실시간 관측 구간 혼잡도가 동률이어서 가장 빠른 {number}번 경로를 안내합니다. 전체 경로 혼잡은 미확정입니다."
    elif status == "tradeoff_alternatives" and mode == "tradeoff_alternatives":
        alternatives = {
            numbers[item["candidate_id"]]
            for item in (decision.get("pareto_alternatives") or [])
            if isinstance(item, Mapping) and isinstance(item.get("candidate_id"), str)
            and item["candidate_id"] in numbers
        }
        if len(alternatives) > 1:
            labels = " · ".join(f"{index}번" for index in sorted(alternatives))
            notice = f"혼잡 근거가 상충해 {labels} 경로를 대안으로 안내합니다. 단일 혼잡 적음 추천은 보류했습니다."

    uncompared = decision.get("uncompared_eligible_ids")
    if isinstance(uncompared, list) and uncompared:
        notice += f" 적격 후보 {len(uncompared)}개는 비교하지 못했습니다."
    risks = decision.get("unobserved_risks")
    if isinstance(cid, str) and isinstance(risks, Mapping):
        risk = risks.get(cid)
        if isinstance(risk, Mapping) and "bus_live" in (risk.get("unobserved_live_modes") or []):
            notice += " 버스 탑승 구간의 실시간 혼잡은 미확인입니다."
    return notice


ToolCall = Callable[[str, Mapping[str, Any]], Mapping[str, Any]]


@dataclass(frozen=True)
class RouteRequest:
    festival_id: str
    destination: dict[str, Any] = field(repr=False)
    travel_mode: str = "transit"
    route_preference: str = "fastest"


@dataclass
class RouteResult:
    outcome: str
    answer: str
    route_request_id: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    used_tools: list[str] = field(default_factory=list)


class RouteAgent:
    """Caller owns the per-conversation ToolExecutor, trace ID, and operation ID.

    A queued request is returned for later polling. A04 owns provider fallback.
    """

    def __init__(self, call_tool: ToolCall):
        self.call_tool = call_tool

    def request(self, request: RouteRequest) -> RouteResult:
        if not isinstance(request.festival_id, str) or not request.festival_id.strip():
            return RouteResult("clarification_needed", "어느 축제에서 출발하시는지 알려주세요.")
        if not isinstance(request.destination, dict) or not request.destination:
            return RouteResult(
                "clarification_needed",
                "돌아갈 목적지를 알려주세요. 아래 '귀가 목적지' 칸에 역이나 장소 이름을 입력해도 돼요.",
            )
        try:
            response = self.call_tool("request_return_route", {
                "festival_id": request.festival_id,
                "destination": request.destination,
                "travel_mode": request.travel_mode,
                "route_preference": request.route_preference,
            })
        except Exception:
            return RouteResult("unavailable", _failure_message("TOOL_UNAVAILABLE"),
                               evidence={"error_code": "TOOL_UNAVAILABLE"}, used_tools=["request_return_route"])
        return self._interpret(response, "request_return_route")

    def check_status(self, route_request_id: str, candidate_id: str | None = None, *, comparison_slot: str | None = None) -> RouteResult:
        if not isinstance(route_request_id, str) or not route_request_id.strip():
            return RouteResult("clarification_needed", "조회할 경로 요청 ID가 필요합니다.")
        args = {"route_request_id": route_request_id}
        if candidate_id is not None:
            args["candidate_id"] = candidate_id
        try:
            response = self.call_tool("get_route_request_status", args)
        except Exception:
            return RouteResult("unavailable", _failure_message("TOOL_UNAVAILABLE"),
                               evidence={"error_code": "TOOL_UNAVAILABLE"}, used_tools=["get_route_request_status"])
        if not isinstance(response, Mapping):
            return RouteResult("unavailable", _failure_message("INVALID_TOOL_RESPONSE"),
                               evidence={"error_code": "INVALID_TOOL_RESPONSE"}, used_tools=["get_route_request_status"])
        if response.get("ok") is True:
            data = response.get("data")
            if isinstance(data, Mapping) and data.get("route_request_id") != route_request_id:
                return RouteResult("unavailable", "요청한 경로와 조회 결과가 일치하지 않습니다.",
                                   used_tools=["get_route_request_status"])
        return self._interpret(response, "get_route_request_status", comparison_slot)

    @staticmethod
    def _interpret(response: Mapping[str, Any], tool_name: str, comparison_slot: str | None = None) -> RouteResult:
        used = [tool_name]
        if not isinstance(response, Mapping):
            return RouteResult("unavailable", _failure_message("INVALID_TOOL_RESPONSE"),
                               evidence={"error_code": "INVALID_TOOL_RESPONSE"}, used_tools=used)
        if response.get("ok") is not True:
            error = response.get("error") or {}
            code = error.get("code") if isinstance(error, Mapping) else None
            return RouteResult("unavailable", _failure_message(code),
                               evidence={"error_code": code}, used_tools=used)

        data = response.get("data")
        if not isinstance(data, Mapping):
            return RouteResult("unavailable", "경로 조회 결과를 확인할 수 없습니다.", used_tools=used)
        status = data.get("route_status")
        route_id = data.get("route_request_id")
        route_id = route_id if isinstance(route_id, str) and route_id else None
        evidence = {key: data[key] for key in (
            "route_status", "provider", "provider_tier", "queried_at", "updated_at",
            "completed_valid_route", "is_mock", "retry_after_s",
            "crowd_status",
        ) if key in data}
        crowd_decision = data.get("crowd_decision")
        notice = ""
        if status == "ready" and crowd_decision is not None:
            if isinstance(crowd_decision, Mapping) and crowd_decision.get("schema_version") == "crowd-d-v1":
                evidence["crowd_decision"] = crowd_decision
            observation = data.get("observation_decision")
            if isinstance(observation, Mapping) and observation.get("scope") == "observed_segments":
                evidence["observation_decision"] = observation
            summary = data.get("crowd_notice") or crowd_decision_notice(data, is_mock=response.get("is_mock") is True)
            if summary:
                notice = " " + summary
        elif status == "ready" and isinstance(data.get("crowd_notice"), str):
            notice = " " + data["crowd_notice"]
        elif status == "ready" and data.get("is_mock") is not True and response.get("is_mock") is not True:
            decision = data.get("observation_decision")
            legacy_candidate_ids = {
                item.get("candidate_id") for item in (data.get("route_candidates") or [])
                if isinstance(item, Mapping) and isinstance(item.get("candidate_id"), str)
            }
            if (isinstance(decision, Mapping) and isinstance(decision.get("message"), str)
                    and (decision.get("scope") != "observed_segments"
                         or decision.get("candidate_id") in legacy_candidate_ids)):
                evidence["observation_decision"] = decision
                notice = " " + decision["message"]
                guide = decision.get("guide")
                if isinstance(guide, Mapping):
                    notice = f" {guide['title']} · {decision['message']}"
                    if guide.get("summary"):
                        notice += f" {guide['summary']} 전체 경로 혼잡은 미확정입니다."
            trial = data.get("multisource_initial_experiment")
            if isinstance(trial, Mapping) and not (isinstance(decision, Mapping) and decision.get("scope") == "observed_segments"):
                candidate_ids = [item.get("candidate_id") for item in data.get("route_candidates", [])
                                 if isinstance(item, Mapping)]
                cid = trial.get("experimental_candidate_id")
                evidence["multisource_initial_experiment"] = trial
                if cid in candidate_ids and trial.get("scope") == "historical_first_boarding_only":
                    period_label = (
                        "2026년 7월 9호선 첫 승차역(일반·급행/방향 구분)"
                        if trial.get("source_period") == "2026_07_line9"
                        else "2026년 3분기 첫 지하철 승차역"
                    )
                    notice += (f" {candidate_ids.index(cid) + 1}번 경로는 {period_label}의"
                               " 과거 평균 범위가 비교 후보보다 낮습니다. 현재 열차나 전체 경로 혼잡 추천은 아닙니다.")
                else:
                    staged = trial.get("staged_selection")
                    if isinstance(staged, Mapping):
                        s_cid = staged.get("selected_candidate_id")
                        if (staged.get("selection_status") == "selected" and s_cid in candidate_ids
                                and staged.get("recommendation_level") == "mode_conditional_recommendation"
                                and s_cid in (staged.get("compared_ids") or [])
                                and len(staged.get("compared_ids") or []) >= 2):
                            basis = ", ".join(staged.get("selection_basis") or [])
                            level = staged.get("recommendation_level")
                            level_label = "간접 지표 참고 안내" if level == "indirect_proxy_guidance" else "수단별 조건부 비교"
                            compared = staged.get("compared_ids") or []
                            cohort = staged.get("feasible_cohort") or []
                            scope_txt = (f" (적격 {len(cohort)}개 중 {len(compared)}개 비교)"
                                         if cohort and compared else "")
                            notice += (f" 단계별 다중 자료 실험[{level_label}]({staged.get('selection_tier')}, 근거: {basis}){scope_txt}에서는 "
                                       f"{candidate_ids.index(s_cid) + 1}번 경로가 조건부 우위입니다. 전체 경로 혼잡 추천은 아닙니다.")
                        elif staged.get("selection_status") == "tradeoff_alternatives":
                            alts = [
                                f"{candidate_ids.index(a['candidate_id']) + 1}번({a.get('signal')})"
                                for a in (staged.get("pareto_alternatives") or [])
                                if isinstance(a, Mapping) and a.get("candidate_id") in candidate_ids
                            ]
                            if alts:
                                notice += (" 수단별 혼잡 근거가 상충해 단일 순위 대신 대안을 병렬 안내합니다: "
                                           + " / ".join(alts) + ". 전체 경로 혼잡 추천은 아닙니다.")

        incidents = data.get("traffic_incidents_reference")
        if status == "ready" and route_id and isinstance(incidents, Mapping):
            evidence["traffic_incidents_reference"] = incidents
            if incidents.get("status") == "available":
                labels = {"accident": "사고", "construction": "공사", "control": "통제", "event": "행사"}
                items = [f"{labels.get(i['type'], '돌발')} · {i['title']} (경로에서 약 {i['distance_m']}m)"
                         for i in incidents.get("items", [])]
                stamp = incidents.get("observed_at") or "시각 미확인"
                notice += f" UTIC {stamp} 기준 " + (
                    " / ".join(items) + ". 경로에 직접 영향을 주는지는 미확인입니다."
                    if items else "주변에 확인된 돌발정보가 없습니다.")
            elif incidents.get("status") in ("stale", "unknown", "failed", "timeout"):
                notice += " 현재 확인 가능한 UTIC 주변 돌발정보가 없습니다."
        onboard = data.get("subway_onboard_reference")
        experimental = data.get("multisource_experiment")
        if (status == "ready" and crowd_decision is None and not data.get("crowd_notice") and isinstance(experimental, Mapping)
                and experimental.get("candidate_id") in {
                    item.get("candidate_id") for item in data.get("route_candidates", [])
                    if isinstance(item, Mapping)}):
            evidence["multisource_experiment"] = experimental
            notice += " 과거 승하차 자료 연결 실험은 현재 추천에 반영하지 않습니다. 접근 도보·대기시간이 미확정이면 자동 탑승 시간대도 미확정입니다."
        if status == "ready" and route_id and isinstance(onboard, dict):
            evidence["subway_onboard_reference"] = onboard
            comparison = onboard.get("comparison") or {}
            options = comparison.get("options") or []
            label = comparison_slot or comparison.get("automatic")
            frame = next((o for o in options if o["label"] == label), None)
            if frame:
                details = []
                for row in comparison["rows"]:
                    cid = row["candidate_id"]
                    if cid not in frame["values"]:
                        continue
                    timing = f" +{row['extra_min']}분" if row.get("extra_min") is not None else ""
                    transfers = f" 환승 {row['transfers']}회" if row.get("transfers") is not None else ""
                    flag = " (비교 중 최저)" if cid in frame["lowest"] else ""
                    details.append(f"{row['number']}번 경로 {row['line']} {row['board']} {row['direction']} "
                                   f"{frame['values'][cid]}%{flag}{timing}{transfers}")
                basis = "선택한 참고 시간" if comparison_slot else "공통 탑승 시간대"
                notice += f" {basis} {label} 첫 승차역 차내 과거 평균(2026년 3분기, 실시간 아님, 최단 대비) " + " / ".join(details)
            elif options:
                notice += " 첫 승차역 과거 평균은 경로 상세에서 비교할 요일과 시간을 선택해 주세요."

            if onboard.get("status") == "not_applicable" and notice.strip():
                return RouteResult("answered", notice.strip(), route_id, evidence, used)
            if onboard.get("status") == "partial" or any(
                isinstance(item, dict) and item.get("station_directions") for item in onboard.get("legs") or []
            ):
                summary = ["서울교통공사 2026년 3분기 승차역 차내 혼잡 과거 평균입니다. 실시간 정보가 아닙니다."]
                for leg in onboard.get("legs") or []:
                    if isinstance(leg, dict) and leg.get("station_directions"):
                        directions = "·".join(d["direction"] for d in leg["station_directions"])
                        summary.append(f"{leg['board_station']}역은 승차 방향 미확정으로 {directions} 통계만 별도로 제공합니다.")
                        continue
                    if not isinstance(leg, dict) or not leg.get("board_station") or leg.get("status") != "partial":
                        continue
                    station = f"{leg['board_station']} {leg.get('direction', '')}"
                    if leg.get("profiles"):
                        days = "·".join(p["day_kind"] for p in leg["profiles"])
                        summary.append(f"{station}은 {days} 시간대별 통계가 있습니다. 탑승 시간은 미확정입니다.")
                    elif leg.get("time_slot") and leg.get("value_pct") is not None:
                        summary.append(f"{station} {leg['day_kind']} {leg['time_slot']} 평균 {leg['value_pct']}%입니다.")
                    else:
                        summary.append(f"{station}은 {leg.get('day_kind', '')} 시간대별 통계가 있습니다.")
                return RouteResult("answered", " ".join(summary) + notice, route_id, evidence, used)
            return RouteResult("answered", "선택 경로의 차내 혼잡 통계를 확인할 수 없습니다." + notice, route_id, evidence, used)
        if status == "ready" and data.get("completed_valid_route") is True and route_id:
            if data.get("crowd_status") == "pending" and crowd_decision is None:
                notice += " 혼잡 비교는 계속 확인 중입니다."
            elif data.get("crowd_status") == "failed" and crowd_decision is None:
                notice += " 혼잡 비교에 실패해 일반 경로만 안내합니다."
            provider = data.get("provider")
            queried_at = data.get("queried_at")
            source = f" 출처: {provider}." if isinstance(provider, str) and provider else " 출처는 확인되지 않았습니다."
            time = f" 조회 시각: {queried_at}." if isinstance(queried_at, str) and queried_at else " 조회 시각은 확인되지 않았습니다."
            mock = " (모의 데이터)" if data.get("is_mock") is True or response.get("is_mock") is True else ""
            return RouteResult("answered", "귀가 경로를 찾았습니다. 귀가 화면에서 확인해 주세요." + notice + source + time + mock,
                               route_id, evidence, used)
        if status in {"queued", "processing"} and route_id:
            return RouteResult("pending", "귀가 경로를 확인하고 있습니다. 잠시 뒤 상태를 다시 확인해 주세요.",
                               route_id, evidence, used)
        error = data.get("error") or {}
        code = error.get("code") if isinstance(error, Mapping) else None
        evidence["error_code"] = code
        if status == "ready":
            return RouteResult("unavailable", "경로 완료 표시가 있지만 유효한 경로를 확인할 수 없습니다.",
                               route_id, evidence, used)
        return RouteResult("unavailable", _failure_message(code), route_id, evidence, used)


def _failure_message(code: Any) -> str:
    if code == "ROUTE_NO_RESULT":
        return "현재 이용 가능한 귀가 경로를 찾지 못했습니다."
    if code in {"ROUTE_TIMEOUT", "TOOL_TIMEOUT"}:
        return "경로 조회 시간이 초과됐습니다. 잠시 뒤 다시 확인해 주세요."
    if code in {"ROUTE_RESULT_EXPIRED", "ROUTE_ACCESS_EXPIRED"}:
        return "이전 경로 조회 결과가 만료됐습니다. 새로 조회해 주세요."
    if code == "FORBIDDEN":
        return "이전 경로를 조회할 권한이 없습니다. 귀가 경로를 새로 조회해 주세요."
    if code == "ROUTE_OVERLOADED":
        return "요청이 몰려 경로 조회를 접수하지 못했습니다. 잠시 뒤 다시 시도해 주세요."
    return "귀가 경로를 확인할 수 없습니다. 다시 조회해 주세요."
