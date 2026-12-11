"""Conservative user-intent preparation for the offline Supervisor boundary.

The A06 caller must authenticate the conversation and supply trusted selection,
destination, and route status context. Free text never creates a destination or ID.
"""

from __future__ import annotations

import re
from typing import Any

from api.schemas.routes import PlaceEndpoint

from agents.conversation_memory import ConversationMemory
from agents.roles.supervisor import SupervisorAgent, SupervisorRequest, SupervisorResult
from agents.safety_gate import emergency_notice


_ROUTE = re.compile(r"귀가|돌아가|집에|길찾기|경로|가는\s*길")
_STATUS = re.compile(r"상태|결과|완료|진행|어떻게\s*됐|다시\s*확인")
_CROWD = re.compile(r"혼잡|붐비|사람\s*많")
_NOTICES = re.compile(r"공지|통제|운영\s*안내")
_DETAIL = re.compile(r"상세|정보|장소|언제|일정")
_SEARCH = re.compile(r"축제|행사|페스티벌|찾아|추천")
_OTHER_INTENT = re.compile(r"날씨|동행|신고|예약|결제|안전")


def prepare_user_handoff(
    message: str, memory: ConversationMemory, *,
    destination: dict[str, Any] | None = None,
    route_request_id: str | None = None,
    festival_query: str | None = None,
) -> SupervisorRequest | None:
    """Return one unambiguous request, or None for an unsupported/mixed intent."""
    if not isinstance(message, str) or not message.strip() or _OTHER_INTENT.search(message):
        return None
    route = bool(_ROUTE.search(message))
    crowd = bool(_CROWD.search(message))
    notices = bool(_NOTICES.search(message))
    if sum((route, crowd, notices)) > 1:
        return None
    if route:
        if _STATUS.search(message):
            return SupervisorRequest("route_status", route_request_id=route_request_id)
        if destination is not None:
            try:
                destination = PlaceEndpoint.model_validate(destination).model_dump(exclude_none=True)
            except ValueError:
                destination = None
        return SupervisorRequest("route", destination=destination)
    if crowd:
        return SupervisorRequest("crowd")
    if notices:
        return SupervisorRequest("notices")
    if memory.festival_id and _DETAIL.search(message) and (
        re.search(r"이\s*축제|선택한\s*축제|그\s*축제", message)
        or not _SEARCH.search(message)
    ):
        return SupervisorRequest("detail")
    if _SEARCH.search(message):
        # A question sentence is not a reliable exact festival name. The caller
        # can provide a separately verified search term; otherwise search broadly.
        return SupervisorRequest("search", query=festival_query)
    return None


def run_user_handoff(
    supervisor: SupervisorAgent, message: str, memory: ConversationMemory, *,
    destination: dict[str, Any] | None = None,
    route_request_id: str | None = None,
    festival_query: str | None = None,
) -> SupervisorResult:
    """Dispatch a prepared request without granting the model any tool authority."""
    notice = emergency_notice(message)
    if notice is not None:
        return SupervisorResult("emergency", notice, memory)
    request = prepare_user_handoff(
        message, memory, destination=destination,
        route_request_id=route_request_id, festival_query=festival_query,
    )
    if request is None:
        return SupervisorResult(
            "clarification_needed", "축제 정보와 귀가 경로 중 무엇을 확인할지 알려주세요.", memory,
        )
    return supervisor.run(request, memory)
