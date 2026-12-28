"""Conservative user-intent preparation for the offline Supervisor boundary.

The A06 caller must authenticate the conversation and supply trusted selection,
destination, and route status context. Festival names are verified by the caller.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from api.schemas.routes import PlaceEndpoint

from agents.conversation_memory import ConversationMemory
from agents.roles.supervisor import SupervisorAgent, SupervisorRequest, SupervisorResult
from agents.safety_gate import emergency_notice


_ROUTE = re.compile(
    r"귀가|돌아가|돌아갈\s*(?:길|래|게|거|건데)|길찾기|경로|가는\s*길"
    r"|(?<![가-힣0-9])(?:(?:우리|저희|내|제)\s*)?집에"
    r"|(?<![가-힣0-9])(?:우리\s*)?집(?:쪽|\s*근처\s*역)?(?:까지(?:만)?|으로|에는)?\s*"
    r"(?:어떻게|어떡해|어케|오또케|가(?:고\s*싶|려|야|자|는\s*(?:길|방법|법|막차))|갈(?:래|게|거|건데)|데려다|안내)"
    r"|(?<![가-힣0-9])목적지(?:까지|(?:으)?로|에)?"
    r"\s+(?:(?:(?:[가-힣]{1,8}로|[가-힣]{1,8}루|[가-힣]{1,8}\s*타고|걸어서|"
    r"곧장|바로|이제|지금|얼른|먼저|그냥|혼자|같이|좀|"
    r"(?:(?:제일|가장|최대한)\s*)?(?:빨리|빠르게)|(?:덜\s*붐비는|빠른)\s*길로)\s*){0,2})"
    r"(?:어떻게|어떡해|어떡게|어케|오또케|어떠케|어디로\s*가|가려|가고\s*싶|갈|가야|갑시다|가자|"
    r"데려다|대려다|안내|(?:길|방법|법|경로)(?:을|를)?\s*(?:좀\s*)?(?:알려|안내|찾아(?:\s*봐)?|보여|부탁)|"
    r"(?:택시|전철|버스|지하철)\s*탈래|"
    r"(?:뭐|무슨\s*(?:버스|지하철|전철|노선|차)|어떤\s*(?:버스|지하철|전철|노선|차)|몇\s*번(?:\s*버스)?|몇\s*호선)\s*타|"
    r"(?:가는\s*)?(?:(?:버스|전철|지하철|기차)\s*)?막차|(?:가는\s*)?마지막\s*(?:버스|전철|지하철)|"
    r"(?:가는|이동하는)\s*(?:방법|법|경로)|"
    r"가는\s*(?:버스|지하철|전철)(?:을|를)?(?:\s*좀요?)?\s*(?:알려|안내|찾아(?:\s*봐)?|보여|부탁)|"
    r"(?:얼마\s*안\s*걸리는|(?:제일|가장)\s*빠른|빠른|최단|덜\s*붐비는|안\s*막히는)\s*(?:길|경로|방법|법))"
    r"|(?<![가-힣0-9])목적지(?:까지|(?:으)?로)(?:요)?\s*(?:[.?!…]+\s*)?$"
)
_OUTBOUND_ACTIVITY = re.compile(
    r"(?:먹으러|놀러|여행|쇼핑|관광).{0,16}가는\s*길"
    r"|(?:축제|페스티벌|행사|공연|불꽃놀이)(?:를|을|도)?\s*(?:보러|구경하러|즐기러)"
)
_ON_THE_WAY_NON_ROUTE = re.compile(
    r"(?:(?:가는|돌아가는|귀가하는)\s*길|귀가\s*길)에.{0,24}"
    r"(?:축제|행사|페스티벌|공연|불꽃놀이|맛집|식당|카페|(?:볼|가\s*볼|들를|먹을)\s*만한|볼거리|볼\s*거|뭐\s*(?:있|먹|볼|할))"
)
_STATUS = re.compile(r"상태|결과|완료|진행|어떻게\s*됐|다시\s*확인")
_CROWD = re.compile(r"혼잡|붐비|사람\s*많")
_LESS_CROWDED_ROUTE = re.compile(r"혼잡\s*(?:이\s*)?적|덜\s*붐비|사람\s*(?:이\s*)?적")
_NOTICES = re.compile(r"공지|통제|운영\s*안내")
_DETAIL = re.compile(r"상세|정보|장소|언제|일정")
_SEARCH = re.compile(r"축제|행사|페스티벌|찾아|추천")
_OTHER_INTENT = re.compile(r"날씨|동행|신고|예약|결제|안전")
_LEGACY_FESTIVAL = re.compile(r"날씨|기온|강수|비\s*오|시설|화장실|주차|수유실")


def has_other_intent(message: str) -> bool:
    return bool(_OTHER_INTENT.search(message))


def _is_route_question(message: str) -> bool:
    return bool(
        _ROUTE.search(message)
        and not _OUTBOUND_ACTIVITY.search(message)
        and not _ON_THE_WAY_NON_ROUTE.search(message)
    )


def departure_festival_name(message: str) -> str | None:
    match = re.match(
        r"^\s*([^.!?\n]{1,80}?)\s*(?:축제|페스티벌)(?:가|이|에서)?\s*(?:끝나|끝난|끝나면|이후|마치)",
        message,
    )
    return match[1].strip() if match else None


def classify_a06_message(message: str, *, route_request_id: str | None = None) -> str:
    """Choose structured dispatch or the existing bounded Festival runner."""
    if not isinstance(message, str) or not message.strip():
        return "clarify"
    if emergency_notice(message) is not None:
        return "emergency"
    legacy = bool(_LEGACY_FESTIVAL.search(message))
    route = _is_route_question(message) or bool(route_request_id and _STATUS.search(message))
    if legacy and (route or _CROWD.search(message) or _NOTICES.search(message)):
        return "clarify"
    if legacy:
        return "festival"
    if route:
        return "clarify" if has_other_intent(message) else "supervisor"
    if _CROWD.search(message) or _NOTICES.search(message) or _SEARCH.search(message):
        return "festival" if has_other_intent(message) else "supervisor"
    # The handoff is not a relevance/security classifier. Unstructured text,
    # including follow-ups without keywords, belongs to the bounded Festival
    # runner with its existing prompt, tool allow-list and selection checks.
    return "festival"


def prepare_user_handoff(
    message: str, memory: ConversationMemory, *,
    destination: dict[str, Any] | None = None,
    route_request_id: str | None = None,
    festival_query: str | None = None,
) -> SupervisorRequest | None:
    """Return one unambiguous request, or None for an unsupported/mixed intent."""
    if not isinstance(message, str) or not message.strip() or has_other_intent(message):
        return None
    less_crowded = bool(_LESS_CROWDED_ROUTE.search(message))
    route = (_is_route_question(message) or bool(route_request_id and _STATUS.search(message))
             or bool(less_crowded and re.search(r"길|경로", message)))
    crowd = bool(_CROWD.search(message)) or less_crowded
    notices = bool(_NOTICES.search(message))
    less_crowded_route = route and less_crowded
    if sum((route, crowd and not less_crowded_route, notices)) > 1:
        return None
    if route:
        if _STATUS.search(message):
            return SupervisorRequest("route_status", route_request_id=route_request_id)
        if destination is not None:
            try:
                destination = PlaceEndpoint.model_validate(destination).model_dump(exclude_none=True)
            except ValueError:
                destination = None
        return SupervisorRequest("route", destination=destination,
                                 route_preference="less_crowded" if less_crowded_route else "fastest")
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
    legacy_festival: Callable[[str, ConversationMemory], SupervisorResult] | None = None,
) -> SupervisorResult:
    """Dispatch a prepared request without granting the model any tool authority."""
    lane = classify_a06_message(message, route_request_id=route_request_id)
    if lane == "emergency":
        return SupervisorResult("emergency", emergency_notice(message), memory)
    if lane == "festival":
        if legacy_festival is not None:
            return legacy_festival(message, memory)
        return SupervisorResult("clarification_needed", "날씨나 시설 정보를 확인할 수 없습니다.", memory)
    if lane == "clarify":
        return SupervisorResult("clarification_needed", "확인할 내용을 한 가지씩 말씀해 주세요.", memory)
    request = prepare_user_handoff(
        message, memory, destination=destination,
        route_request_id=route_request_id, festival_query=festival_query,
    )
    if request is None:
        return SupervisorResult(
            "clarification_needed", "축제 정보와 귀가 경로 중 무엇을 확인할지 알려주세요.", memory,
        )
    return supervisor.run(request, memory)
