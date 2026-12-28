"""Offline Supervisor handoff for Festival and Route.

The caller owns authentication, intent extraction, conversation persistence and
tool budgets. This module does not call administrative or recovery APIs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agents.conversation_memory import ConversationMemory, advance_memory
from agents.roles.festival import FestivalAgent, FestivalRequest, FestivalResult
from agents.roles.route import RouteAgent, RouteRequest


@dataclass(frozen=True)
class SupervisorRequest:
    intent: str
    festival_id: str | None = None
    destination: dict[str, Any] | None = field(default=None, repr=False)
    travel_mode: str = "transit"
    route_preference: str = "fastest"
    query: str | None = None
    route_request_id: str | None = None


@dataclass(frozen=True)
class SupervisorResult:
    outcome: str
    answer: str
    memory: ConversationMemory
    handoff: str | None = None
    route_request_id: str | None = None


class SupervisorAgent:
    """Route explicit structured requests; never select a search result by rank."""

    def __init__(self, festival: FestivalAgent, route: RouteAgent):
        self.festival = festival
        self.route = route

    def run(self, request: SupervisorRequest,
            memory: ConversationMemory) -> SupervisorResult:
        if request.intent == "route_status":
            if not request.route_request_id:
                return SupervisorResult("clarification_needed", "조회할 경로 요청 ID가 필요합니다.", memory)
            result = self.route.check_status(request.route_request_id)
            return SupervisorResult(result.outcome, result.answer, memory,
                                    "Route", result.route_request_id)
        if request.intent == "search":
            result = self.festival.run(FestivalRequest(intent="search", q=request.query))
            return self._festival_result(result, memory)

        if request.intent not in {"detail", "crowd", "notices", "route"}:
            return SupervisorResult("clarification_needed", "무엇을 확인할지 알려주세요.", memory)

        festival_id = request.festival_id or memory.festival_id
        if not festival_id:
            return SupervisorResult("clarification_needed", "어느 축제인지 선택해 주세요.", memory)

        # Verify a newly selected festival before changing conversation scope or
        # passing its ID to Route. A mismatched/unavailable detail cannot select it.
        if request.festival_id and request.festival_id != memory.festival_id:
            detail = self.festival.run(FestivalRequest(intent="detail", festival_id=festival_id))
            if not self._has_selected_evidence(detail, festival_id):
                return SupervisorResult(
                    "clarification_needed" if detail.outcome == "clarification_needed" else "unavailable",
                    detail.answer, memory, "Festival")
            try:
                memory = advance_memory(memory, festival_id=festival_id)
            except ValueError:
                return SupervisorResult("unavailable", "축제 ID를 확인할 수 없습니다.",
                                        memory, "Festival")
            if request.intent == "detail":
                return self._festival_result(detail, memory)

        if request.intent == "route":
            if not request.destination:
                return SupervisorResult(
                    "clarification_needed",
                    "돌아갈 목적지를 알려주세요. 아래 '귀가 목적지' 칸에 역이나 장소 이름을 입력해도 돼요.",
                    memory,
                )
            result = self.route.request(RouteRequest(
                festival_id=festival_id, destination=request.destination,
                travel_mode=request.travel_mode,
                route_preference=request.route_preference))
            return SupervisorResult(result.outcome, result.answer, memory,
                                    "Route", result.route_request_id)

        result = self.festival.run(FestivalRequest(intent=request.intent,
                                                   festival_id=festival_id))
        if result.outcome == "answered" and result.evidence and not self._has_selected_evidence(result, festival_id):
            return SupervisorResult("unavailable", "선택한 축제와 결과가 일치하지 않습니다.",
                                    memory, "Festival")
        return self._festival_result(result, memory)

    @staticmethod
    def _has_selected_evidence(result: FestivalResult, festival_id: str) -> bool:
        return (result.outcome == "answered" and len(result.evidence) == 1 and
                result.evidence[0].get("festival_id") == festival_id)

    @staticmethod
    def _festival_result(result: FestivalResult,
                         memory: ConversationMemory) -> SupervisorResult:
        return SupervisorResult(result.outcome, result.answer, memory, "Festival")
