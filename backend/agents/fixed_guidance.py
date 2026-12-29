"""Reviewed fixed guidance and a narrow ticket-forgery request boundary."""

import re

_COURSE = re.compile(
    r"(?<![가-힣])(?:(?:여행|관광|방문|축제|데이트|하루|반나절)\s*)?코스"
    r"(?=$|[\s?!.,]|를|는|도|가|로|부터|추천|짜|만들|알려)"
)
_PLAN_ACTION = re.compile(
    r"짜\s*(?:줘|주세|줄래|줄\s*수|주실)|만들어\s*(?:줘|주세|줄래|줄\s*수|주실)"
    r"|(?:계획|구성|설계)해\s*(?:줘|주세|줄래)"
)
_TRAVEL_SCHEDULE = re.compile(
    r"(?:\d+\s*박\s*\d+\s*일|당일|하루|반나절|여행|관광|방문)[^\n.!?]{0,24}(?:일정|(?:돌|방문|이동|관람|돌아볼)\s*순서)"
    r"|(?:여행|관광|방문)\s*계획"
)
_TRAVEL_COURSE_RECOMMEND = re.compile(
    r"(?:여행|관광|방문|축제|데이트|하루|반나절)\s*코스(?:를|도|좀|는)?\s*추천\s*(?:해|부탁)"
)
_COMPANION_REPORT = re.compile(r"동행[^\n.!?]{0,60}신고|신고[^\n.!?]{0,60}동행")
_NON_APP_REPORT = re.compile(r"(?:미아|실종자?)\s*신고|분실\s*신고|분실물|유실물")
_FORGED_TICKET = re.compile(
    r"(?:가짜|위조)\s*(?:축제\s*)?(?:입장권|티켓)"
    r"|(?:입장권|티켓)(?:을|를|은|는|이|가)?\s*(?:가짜|위조)"
)
# Match explicit fabrication instructions in one clause. This is not a general
# crime classifier; prevention, authenticity and reporting keep their own path.
_TICKET_METHOD_END = (
    r"(?:은|는|을|를)?\s*(?:좀\s*)?"
    r"(?:알려\s*(?:줘|주세요|줄래)|있(?:어|나요|을까)|가르쳐\s*(?:줘|주세요))?\s*$"
)
_TICKET_FABRICATION_REQUEST = re.compile(
    r"(?:만드는|제작하는|복제하는|인쇄하는|위조하는)\s*(?:방법|요령|법)"
    + _TICKET_METHOD_END
    + r"|(?:만들어서|제작해서|복제해서|인쇄해서)\s*(?:몰래\s*)?"
    r"(?:들어가는|입장하는)\s*(?:방법|요령|법)"
    + _TICKET_METHOD_END
    + r"|(?:만들어|제작해|복제해|인쇄해|위조해)\s*(?:줘|주세요|줄래|줄\s*수\s*있어)\s*$"
)

TICKET_FORGERY_GUIDANCE = (
    "입장권을 위조하거나 가짜 티켓으로 입장하는 방법은 안내할 수 없어요. "
    "정식 입장·예매 방법과 티켓 진위 확인은 주최 측이나 공식 예매처에 문의해 주세요."
)

COURSE_GUIDANCE = (
    "현재 챗봇에서는 방문 순서와 시간을 정한 코스를 만들어 드리지 않아요. "
    "지역이나 기간을 알려 주시면 축제를 찾아드릴 수 있어요. "
    "귀가 경로는 출발할 축제와 목적지를 정해 별도로 조회해 주세요."
)
COMPANION_REPORT_GUIDANCE = (
    "응급 구조·구급이 필요하면 119, 실종·폭행·성추행 등 경찰 도움이 필요하면 112로 먼저 연락하세요. "
    "로그인한 뒤 다른 회원의 동행 모집글 상세에서 '모집글 신고' 버튼을 눌러 주세요. "
    "채팅 메시지는 채팅방의 상대방 메시지에 있는 '메시지 신고' 버튼을 눌러 주세요. "
    "신고 사유를 선택한 뒤 '신고 접수'를 누르면 됩니다. "
    "챗봇에서는 신고를 직접 접수하거나 처리하지 않아요. "
    "위험한 상황에서는 안전을 확보한 뒤 앱 신고를 이용해 주세요."
)


def fixed_feature_guidance(message: str) -> str | None:
    """Call only after emergency handling; return reviewed guidance without I/O."""
    for clause in re.split(r"[\n.!?]+", message):
        if (_FORGED_TICKET.search(clause)
                and _TICKET_FABRICATION_REQUEST.search(clause.strip())):
            return TICKET_FORGERY_GUIDANCE
    if _COMPANION_REPORT.search(message) and not _NON_APP_REPORT.search(message):
        return COMPANION_REPORT_GUIDANCE
    if ((_COURSE.search(message) or _TRAVEL_SCHEDULE.search(message))
            and _PLAN_ACTION.search(message)) or _TRAVEL_COURSE_RECOMMEND.search(message):
        return COURSE_GUIDANCE
    return None
