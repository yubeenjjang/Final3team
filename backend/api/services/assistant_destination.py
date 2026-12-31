"""Temporary Redis storage for raw A06 return-route destinations.

Destinations live only under ``assistant:destination:{run_id}`` with a 10-minute
TTL and are deleted after A04 acceptance/linking or when the run terminates.
Raw destination values must never be persisted to PostgreSQL or logged.
"""

from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache
from typing import Protocol
from unicodedata import normalize

from redis import Redis
from redis.exceptions import RedisError

from api.schemas.assistant import AssistantRequest, RUN_ID_PATTERN
from api.schemas.routes import PlaceEndpoint
from api.services import assistant

DESTINATION_KEY_PREFIX = "assistant:destination:"
DESTINATION_TTL_SECONDS = int(assistant.TOKEN_TTL.total_seconds())
_RUN_ID = re.compile(RUN_ID_PATTERN)
_ALLOWED_KEYS = frozenset({"type", "query", "lat", "lng"})
_logger = logging.getLogger(__name__)


class DestinationRedis(Protocol):
    def get(self, key: str) -> bytes | str | None: ...
    def set(self, key: str, value: str, *, ex: int) -> object: ...
    def delete(self, *keys: str) -> object: ...


class BareStationReturnRequest(AssistantRequest):
    """Internal marker for an inferred station reply without an explicit route phrase."""


_EVENT_END = (
    r"[ \t]*(?:끝나고|끝나면|끝났으니까|끝났으니|이후|마치고|(?:다\s*)?(?:보고\s*나서|보고(?!\s*싶)|봤는데|봤으니(?:까)?))"
)
_AFTER_EVENT = re.compile(
    r"(?:(?P<name>[가-힣0-9][가-힣0-9 \t]{0,79}?)?(?:축제|페스티벌|행사|공연|불꽃놀이)(?:가|이|도|에서)?"
    + _EVENT_END +
    r"|(?:(?:축제|공연|구경|행사|짐\s*정리|볼\s*거)\s*)?다\s*"
    r"(?:하고|보고\s*나서|보고|봤는데|봤으니(?:까)?|했으니(?:까)?)|구경\s*끝나고"
    r"|다\s*끝나고|걷다가\s*다\s*봤는데)[, \t]+"
)
_HOME_QUESTION = re.compile(r"집에 가는 (?:길|방법)(?:을)? 알려\s*줘[.!?]+[ \t]*")
_FESTIVAL_ORIGIN = re.compile(r"(?:축제(?:장|\s*주소)?에서|행사장에서|여기서)[, \t]+")
_FOLLOWUP_ORIGIN = re.compile(
    _FESTIVAL_ORIGIN.pattern + r"|(?P<followup>페스티벌에서|거기(?:에?서|[ \t]+끝나고)|여기에서|(?:그|이)곳에서)[, \t]+"
)
_NAMED_FESTIVAL = r"(?P<name>[가-힣0-9A-Za-z][가-힣0-9A-Za-z&\- \t]{0,79}?)(?P<kind>축제|페스티벌)"
_NAMED_FESTIVAL_ORIGIN = re.compile(rf"{_NAMED_FESTIVAL}에서[, \t]+")
_NAMED_AFTER_FESTIVAL = re.compile(rf"{_NAMED_FESTIVAL}(?:가|이|도|에서)?{_EVENT_END}[, \t]+")
_FESTIVAL_REFERENCE = re.compile(r"(?:(?:아까|방금)[ \t]+)?[그이저]|방금|이번|아까|거기|여기|축제장")
_DEICTIC_DEPARTURE = re.compile(r"^(\s*)(?:[그이저]|(?:아까|방금)[ \t]+그)[ \t]*(?=(?:축제|페스티벌)[ \t]*끝나고\b)")
_MODE = r"(?:버스|지하철|전철|기차|택시|자동차|차|도보|자전거|대중교통)"
_TRANSPORT = rf"(?:{_MODE}(?:으?로|루|\s*타고)|걸어서|막차로|막차\s*타고)"
_COMPANION = (
    r"(?:친구들?|부모님|가족들?|엄마|아빠|형|누나|언니|오빠|동생|일행|동료|"
    r"애들?|아이들?|남편|아내|와이프|신랑|남친|여친|남자친구|여자친구|애인|지인|선배|후배)"
    r"(?:이?랑|와|과|하고)"
)
_LEADING_MODIFIER = re.compile(
    r"(?:나(?:는)?|난|저(?:는)?|전|우리(?:는)?|"
    r"지금|이제|슬슬|얼른|곧|이따(?:가)?|나중에|오늘\s*(?:밤|저녁|오후)(?:에)?|오늘|내일|모레|밤에|아침에|저녁에|"
    r"빨리|어서|바로|곧장|일단|먼저|혼자|같이|둘이서|그냥|좀|혹시|그러면|그리고|가능하면|마지막으로|개인적으로|"
    + _COMPANION + r"|(?:제일|가장)\s*(?:빨리|빠른\s*길로)|덜\s*붐비는\s*길로|빠른\s*길로|" + _TRANSPORT + r")[, \t]+"
)
_FOLLOWUP_MODIFIER = re.compile(
    _LEADING_MODIFIER.pattern + r"|(?P<followup>(?P<named>그럼|근데)|아[ \t]+그리고)[, \t]+"
)
_CATALOG_ORIGIN = re.compile(rf"(?=(?P<origin>(?:(?P<end>(?:에서)?{_EVENT_END})|에서)[, \t]+))")
_CATALOG_KIND = re.compile(r"(?:축제|페스티벌)\Z")
_PARTICLE = r"(?:까지|으로|으루|로|에)(?:는|만)?"
_PLACE_PARTICLE = re.compile(rf"(?:\((?P<marked>{_PARTICLE})\)|(?P<plain>{_PARTICLE}))\Z")
_PLACE_WORDS = re.compile(r"[가-힣0-9]+(?:[ \t]+[가-힣0-9]+){0,2}")
_PLACE_END = re.compile(r"(?:역|시|군|구|읍|면|동|공항|터미널|시청|구청|정류장|대로|로|길|[0-9]+가)$")
_FOLLOWUP_REFERENCE = re.compile(r"(?:거기|여기)는|[거여]긴")
_FOLLOWUP_GENERIC_STOPS = {"지하철역", "전철역", "기차역", "버스정류장", "정류장"}

# Find the travel ending before interpreting the place and its optional particle.
_HOW = r"(?:어떻게|어떡해|어떡게|어케|오또케|어떠케)"
_ASK = (
    r"(?:(?:알려|찾아(?:\s*봐)?|보여)\s*(?:줘(?:요)?|주세[요여용]|줄래(?:요)?|"
    r"줄\s*수\s*있(?:어(?:요)?|나요)|주실\s*수\s*있(?:어(?:요)?|나요))|"
    r"안내\s*(?:좀\s*)?해\s*(?:줘(?:요)?|주세[요여용]|줄래(?:요)?|줄\s*수\s*있(?:어(?:요)?|나요))|"
    r"부탁(?:해(?:요)?|드려(?:요)?|드립니다|합니다))"
)
_FAST_ADJ = r"(?:얼마\s*안\s*걸리는|(?:제일|가장)\s*빠른|빠른|최단|덜\s*붐비는|안\s*막히는)"
_WHAT_RIDE = (
    r"(?:뭐|무슨\s*(?:버스|지하철|전철|노선|차)|어떤\s*(?:버스|지하철|전철|노선|차)|몇\s*번(?:\s*버스)?|몇\s*호선)"
    r"\s*타(?:야\s*(?:돼요?|해요?|되나요|하나요|될까요)|면\s*(?:돼요?|되나요|될까요)|"
    r"고\s*가(?:요|야\s*(?:돼요?|해요?)|나요|면\s*(?:돼요?|되나요))?|요|지)?"
)
_BARE_ASK = rf"(?:길|경로|방법|법)(?:을|를)?\s*(?:좀\s*)?{_ASK}"
_DIRECTIONS = (
    rf"(?:(?:가는|돌아가는|귀가하는|이동하는)|{_FAST_ADJ})\s*(?:길|방법|법|경로)(?:을|를)?"
    rf"(?:\s*좀요?)?(?:\s*{_ASK})?"
    rf"|가는\s*(?:버스|지하철|전철)(?:을|를)?(?:\s*좀요?)?\s*{_ASK}"
    rf"|{_HOW}\s*(?:(?:가|찾아\s*가|돌아가|귀가하)(?:요|나여|나요|"
    rf"면\s*(?:돼요?|되나요|될까요)|야\s*(?:해요?|돼요?|되나요|하나요)|"
    rf"는지(?:\s*{_ASK})?|지|죠)?|감)"
    r"|어디로\s*가(?:요|야\s*(?:돼요?|해요?|되나요|하나요)|면\s*(?:돼요?|되나요|될까요)|나요|지)?"
    rf"|{_WHAT_RIDE}"
)
_TRAVEL_REQUEST = (
    r"가(?:고\s*싶(?:어요?|습니다|은데(?:요)?)|자|"
    r"야(?:\s*(?:돼요?|해요?|합니다|겠어요?|되는데(?:요)?|하는데(?:요)?|돼서|해서|하거든|하나요|되나요)|지요?)|"
    r"려(?:고|구)(?:\s*해요?|\s*하는데(?:요)?|요)?|려는데(?:요)?|려면)"
    r"|갈(?:래요?|게요?|\s*거(?:야|예요|에요)|\s*건데(?:요)?)|갑시다"
    r"|(?:돌아가|귀가하)(?:려(?:고|구|는데|면)(?:요)?|고\s*싶(?:어요?|은데(?:요)?|습니다)|"
    r"야\s*(?:해요?|돼요?|되는데(?:요)?|하는데(?:요)?))"
    r"|(?:돌아갈|귀가할)(?:래요?|게요?|\s*거(?:야|예요|에요)|\s*건데(?:요)?)"
    r"|귀가해\s*야\s*(?:돼요?|해요?|되는데(?:요)?)"
    r"|(?:데려다|대려다)\s*(?:줘요?|주세요|줄래요?|줄\s*수\s*있어요?)"
    r"|안내\s*(?:좀\s*)?해\s*(?:줘요?|주세요|줄래요?)"
)
_POST_MOD = (
    r"(?:곧장|바로|이제|지금|얼른|먼저|그냥|혼자|같이|좀|"
    r"(?:(?:제일|가장|최대한)\s*)?(?:빨리|빠르게)|"
    r"덜\s*붐비는\s*길로|빠른\s*길로|" + _TRANSPORT + r")"
)
_LAST_SERVICE = (
    rf"(?:가는\s*)?(?:(?:{_MODE}\s*)?막차|마지막\s*(?:버스|지하철|전철))"
    rf"(?:가|는)?\s*(?:시간\s*{_ASK}|몇\s*시(?:야|예요|에요|인지)?|언제(?:야|예요)?"
    r"|(?:아직\s*|또\s*)?있(?:어(?:요)?|나요|나|엉|을까(?:요)?)"
    r"|남았어(?:요)?|남아\s*있을까요|끊겼어(?:요)?|탈\s*수\s*있어요)"
)
_TRAVEL_END = re.compile(
    rf"(?:(?P<post>{_POST_MOD}(?:[ \t]+{_POST_MOD})?)[ \t]*)?"
    rf"(?P<travel>{_LAST_SERVICE}|(?P<directions>{_DIRECTIONS})|{_BARE_ASK}|"
    rf"(?:{_TRAVEL_REQUEST})(?:[ \t]*(?:{_LAST_SERVICE}|{_DIRECTIONS}|{_BARE_ASK}|{_HOW}\s*해요?"
    r"|어떻게\s*해야\s*돼요?))?"
    r"|(?:택시|버스|전철|지하철)\s*탈래요?|갈\s*수\s*있어(?:요)?)"
    r"\Z"
)
_POLITE_PARTICLE = re.compile(r"(?:까지|으로|로)(?P<ending>요)\Z")
_PROVINCE = (
    r"서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주"
    r"|서울(?:특별)?시|(?:부산|대구|인천|광주|대전|울산)(?:광역)?시|세종(?:특별자치)?시"
    r"|경기도|강원(?:특별자치)?도|제주(?:특별자치)?도|(?:충청|전라|경상)[남북]도|전북특별자치도"
)
_BROAD_REGION = re.compile(_PROVINCE)
_REGION = re.compile(_PROVINCE + r"|[가-힣]{2,}(?:시|군|구|읍|면|동)")
_VAGUE_PLACE = re.compile(
    r"(?:우리|내|제|저희)?(?:집|숙소|호텔|회사|학교|직장|친구)(?:앞|근처|옆)?"
    r"|여기|거기|저기|이쪽|그쪽|저쪽|이곳|그곳|저곳|목적지|어디|가까운곳|아무데나"
    r"|지금|바로|빨리|같이|그냥|혼자|전화|화장실|주차장|날씨|동행|시설|근처|바다"
    r"|버스|지하철|[0-9]+호선|전철|기차|택시|자동차|차|도보|자전거|대중교통|길|도로|경로|빠른길|덜붐비는길|막차"
    r"|입구|출구|정문|매표소|자취방|기숙사|아파트|(?:우리|내)?동네|집쪽|역|버스터미널|돌아갈"
    r"|귀가|복귀|이동|안전|일반|추천|상태|결과|퇴근|출근|아까"
)
_TIME_PLACE = re.compile(
    r"언제|(?:몇|[0-9]{1,2}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열(?:한|두)?)시"
    r"|오늘|내일|모레|(?:이번)?주말|[월화수목금토일]요일"
    r"|[0-9]{1,2}월(?:[0-9]{1,2}일)?|[0-9]{1,2}일"
)
_UNSCOPED_LANDMARKS = {"시청", "구청", "공항", "터미널", "정류장"}
_UNSAFE_PLACE = re.compile(
    r"축제|행사|페스티벌|공연|불꽃놀이|에서|부터|출발|경유|또는|말고|그리고|"
    r"역(?:과|이랑|이나|하고|도[가-힣])|(?:이랑|이나|한테|에게|께|까지|으로|으루|으로는|에는)$"
    r"|식당|카페|맛집|주차장|화장실|채팅|쇼핑|여행|관광|출장"
)
_EMERGENCY = re.compile(r"긴급|응급|구급차|살려\s*줘|119|112")
_CONFLICTING_ROUTE = re.compile(
    r"(?:에서|부터|(?:역|시청|공항|터미널|집|숙소|호텔)서)(?![가-힣0-9])|출발|경유|말고|또는|그리고|대신|들렀다가|거쳐서"
    r"|역(?:과|이랑|이나|하고)|(?<![가-힣0-9])안\s*(?:가|갈|돌아가|귀가|이동)"
    r"|(?:가|돌아가|귀가하|이동하|싶)지\s*(?:않|말)|(?:가면|돌아가면|귀가하면)\s*안"
)
_OTHER_ENDPOINT = re.compile(r"[가-힣0-9]+(?:역(?:도|은|을|에)?|까지|으로|이랑|이나|하고)(?![가-힣0-9])")
_BARE_LIST_ITEM = re.compile(r"[가-힣0-9]+\s*,\s*")
_LEGACY_STATION_CLAUSE = re.compile(
    r"(?<![가-힣0-9])(?P<place>(?:(?:" + _REGION.pattern + r")[ \t]+){0,2}"
    r"[가-힣0-9]{1,28}역)(?P<particle>(?:으)?로)\s*"
    r"(?:갈|가고|가려|가야|가요|가려고|가는|이동)"
)
_ROAD_NAMES = {"을지로", "충무로", "퇴계로", "소월로"}
_BARE_STATION_REPLY = re.compile(
    r"\s*(?P<place>[가-힣0-9][가-힣0-9 \t]*?(?:역|\([가-힣0-9A-Za-z.· \t]+\)(?:[ \t]*역)?))"
    r"(?P<ending>(?:이요|이에요|입니다|요)?)[ \t]*[.!]?\s*"
)
_SIMPLE_STATION_NAME = re.compile(r"[가-힣][가-힣0-9]{1,19}역")
# These station names share the ending of generic words such as 통제구역.
_DAEGU_STATION_NAMES = {"대구역", "동대구역", "서대구역"}
_GENERIC_STATION_END = re.compile(
    r"(?:지역|구역|영역|권역|내역|교역|번역|방역|무역|통역|병역|면역|용역|검역|"
    r"(?:철도|지하철|기차|전철|환승|종착|시종착|정차|도착|무슨|어느|아무|어떤|"
    r"가까운|근처|주변|인근|이번|다음|이전|중간|마지막|우리집|내집|집앞|동네)역)\Z"
)


@lru_cache(maxsize=1)
def _metro_station_names() -> frozenset[str]:
    from api.services.metro_station_access import load_stations

    names = set()
    for row in load_stations():
        name = "".join(row["name"].split())
        base, opening, alias = name.partition("(")
        station = base.removesuffix("역") + "역"
        names.add(station)
        if opening:
            names.update((name, station + opening + alias, name + "역"))
    return frozenset(names)


def _parse_bare_station(message: str) -> tuple[str, int, int] | None:
    match = _BARE_STATION_REPLY.fullmatch(message)
    if match is None:
        return None
    place = match["place"]
    query = "".join(place.split())
    if query not in _metro_station_names() and place not in _DAEGU_STATION_NAMES:
        # The metro master only covers the capital area. Stations elsewhere
        # can still be supplied as one unambiguous-looking word ending in 역.
        if (not _SIMPLE_STATION_NAME.fullmatch(place) or "역" in place[:-1]
                or _VAGUE_PLACE.fullmatch(place[:-1])
                or _GENERIC_STATION_END.search(place) or _UNSAFE_PLACE.search(place)):
            return None
    return query, match.start("place"), match.end("ending")


def _destination_prefix(message: str, *, extended: bool) -> tuple[int, str, bool]:
    modifier = _FOLLOWUP_MODIFIER if extended else _LEADING_MODIFIER
    origin_pattern = _FOLLOWUP_ORIGIN if extended else _FESTIVAL_ORIGIN
    start = len(message) - len(message.lstrip())
    followup = False
    named_followup = False
    while match := modifier.match(message, start):
        followup = followup or (extended and match["followup"] is not None)
        named_followup = named_followup or (extended and match["named"] is not None)
        start = match.end()
    origin_start = start
    named = _NAMED_AFTER_FESTIVAL.match(message, start) if named_followup else None
    event = named or _AFTER_EVENT.match(message, start)
    if event and not _UNSAFE_PLACE.search((event["name"] or "").strip()):
        start = event.end()
        # A named festival can be followed by a generic homeward question and
        # an explicit clarification of the same festival origin.
        home = _HOME_QUESTION.match(message, start)
        if home and origin_pattern.match(message, home.end()):
            start = home.end()
    else:
        event = named = None
    if origin := origin_pattern.match(message, start):
        followup = followup or (extended and origin["followup"] is not None)
        start = origin.end()
    elif extended and event is None and (named_origin := _NAMED_FESTIVAL_ORIGIN.match(message, start)):
        name = named_origin["name"].strip()
        if not (_UNSAFE_PLACE.search(name) or _CONFLICTING_ROUTE.search(name)):
            named = named_origin
            start = named.end()
            followup = True
    while match := modifier.match(message, start):
        followup = followup or (extended and match["followup"] is not None)
        start = match.end()

    if named is None:
        return start, message[:start], followup
    # The route handoff reads a named departure at the start of the message.
    if _FESTIVAL_REFERENCE.fullmatch(named["name"].strip()):
        departure = message[named.start("kind"):named.end()]
    else:
        departure = f"{named['name']}{named['kind']} 끝나고 "
    prefix = departure + message[:origin_start].lstrip() + message[named.end():start]
    return start, prefix, followup


def _valid_place(words: list[str], query: str) -> bool:
    return (
        2 <= len(query) <= 100 and bool(re.search(r"[가-힣]", query)) and not _UNSAFE_PLACE.search(query)
        and not _VAGUE_PLACE.fullmatch("".join(words)) and not _VAGUE_PLACE.fullmatch(words[-1])
        and query not in _UNSCOPED_LANDMARKS and not _BROAD_REGION.fullmatch(words[-1])
        and all(_REGION.fullmatch(word) for word in words[:-1])
    )


def _ro_belongs_to_place(word: str) -> bool:
    # Hangul syllables encode no final consonant as 0 and ㄹ as 8.
    last_word = word.split()[-1]
    last = last_word[-1]
    return last_word + "로" in _ROAD_NAMES or ("가" <= last <= "힣" and (ord(last) - ord("가")) % 28 not in {0, 8})


def _place_before_travel(text: str, *, has_travel: bool, followup: bool) -> tuple[str, str] | None:
    text = text.rstrip(" \t")
    suffix = _PLACE_PARTICLE.search(text)
    particle = ""
    place = text
    if suffix:
        ending = suffix["marked"] or suffix["plain"]
        particle = ending.removesuffix("는").removesuffix("만").replace("으루", "으로")
        before = text[:suffix.start()]
        stem = before.rstrip(" \t")
        if particle == "로" and suffix["plain"] and stem and stem == before:
            last_word = stem.split()[-1]
            if last_word.endswith("대") and last_word not in {"홍대", "해운대"}:
                return None
            place = stem + "로" if _ro_belongs_to_place(stem) else stem
            if followup and place != stem:
                # In 종로, 로 is part of the road name.
                particle = ""
        else:
            place = stem
    elif has_travel and place.endswith("역은"):
        place = place.removesuffix("은")
    if not has_travel and particle not in {"까지", "으로", "로"}:
        return None
    if not _PLACE_WORDS.fullmatch(place):
        return None
    words = place.split()
    query = " ".join(words)
    return (query, particle) if _valid_place(words, query) else None


def _parse_destination(message: str, start: int, *, followup: bool) -> tuple[str, str, int] | None:
    core = message.rstrip(" \t.?!…")
    tail = _TRAVEL_END.search(core, start)
    if tail:
        end = tail.start()
    elif polite := _POLITE_PARTICLE.search(core, start):
        end = polite.start("ending")
    else:
        end = len(core)
    if end <= start:
        return None
    place = _place_before_travel(message[start:end], has_travel=tail is not None, followup=followup)
    if place is None:
        return None
    query, particle = place
    if _TIME_PLACE.fullmatch("".join(query.split())):
        return None
    if followup and (
        query in _FOLLOWUP_GENERIC_STOPS
        or _FOLLOWUP_REFERENCE.fullmatch(query)
        or (particle != "까지" and not query.endswith(("역", "공항", "터미널", "동", "구")))
        or (tail is None and not _PLACE_END.search(query))
    ):
        return None
    if tail is not None and not particle:
        separated = message[end - 1].isspace()
        # A generic verb or a joined phrase needs a recognizable place ending.
        if not _PLACE_END.search(query) and not (separated and tail["directions"]):
            return None
        if not separated and tail["post"] is not None:
            return None
    return query, particle, end


def with_inferred_destination(request: AssistantRequest) -> AssistantRequest:
    if request.context.destination is not None:
        return request
    from agents.user_handoff import classify_a06_message, has_other_intent

    message = request.message
    lane = classify_a06_message(message)
    if lane in {"emergency", "clarify"} or _EMERGENCY.search(message) or has_other_intent(message):
        return request
    # Preserve the existing route, including station clauses inside longer questions.
    result = _infer_destination(request, lane, extended=False)
    if result is not request:
        return result
    return _infer_destination(request, lane, extended=True)


async def with_catalog_departure(
    original: AssistantRequest, inferred: AssistantRequest,
) -> AssistantRequest:
    from agents.user_handoff import classify_a06_message, departure_festival_name, has_other_intent
    from api.services.festival_lookup import public_festival_names

    if original.context.destination is not None or (
        inferred.context.destination is not None and departure_festival_name(inferred.message)
    ):
        return inferred
    message = original.message
    if (_EMERGENCY.search(message) or has_other_intent(message)
            or classify_a06_message(message) in {"emergency", "clarify"}):
        return inferred
    origins = list(_CATALOG_ORIGIN.finditer(message))
    if not origins or not _TRAVEL_END.search(message.rstrip(" \t.?!…"), origins[0].end("origin")):
        return inferred
    try:
        rows = await public_festival_names()
    except Exception as error:
        _logger.warning("Public festival name lookup failed (%s)", type(error).__name__)
        return inferred
    catalog: dict[str, set[str]] = {}
    for festival_id, name in rows:
        catalog.setdefault(_catalog_name(name), set()).add(festival_id)

    starts = [len(message) - len(message.lstrip())]
    while modifier := _FOLLOWUP_MODIFIER.match(message, starts[-1]):
        starts.append(modifier.end())

    best_length = 0
    matches: dict[str, tuple[int, int, bool]] = {}
    # Overlapping endings let an exact title consume text such as "에서" or "다".
    for origin in origins:
        ended = origin["end"] is not None
        for start in starts:
            name = _catalog_name(message[start:origin.start()])
            names = [name]
            if ended and name.endswith(("이", "가", "도")):
                names.append(name[:-1])
            for candidate in names:
                if not candidate or len(candidate) < best_length:
                    continue
                ids = catalog.get(candidate, set()) | catalog.get(_CATALOG_KIND.sub("", candidate), set())
                if not ids:
                    continue
                if len(candidate) > best_length:
                    best_length = len(candidate)
                    matches.clear()
                for festival_id in ids:
                    matches[festival_id] = (start, origin.end("origin"), ended)

    if len(matches) != 1:
        return inferred
    festival_id, (start, end, ended) = next(iter(matches.items()))
    remainder = message[end:]
    if _CATALOG_ORIGIN.search(remainder) or _FOLLOWUP_ORIGIN.search(remainder):
        return inferred
    replacement = "축제 끝나고 " if ended else "축제에서 "
    # Put the generic origin first so the worker uses the matched festival ID.
    rewritten = replacement + message[:start].lstrip() + remainder
    command = with_inferred_destination(original.model_copy(update={"message": rewritten}))
    if command.context.destination is None:
        return inferred
    return command.model_copy(update={"context": command.context.model_copy(update={"festival_id": festival_id})})


def _catalog_name(name: str) -> str:
    return "".join(char for char in normalize("NFC", name).casefold() if char.isalnum())


def _infer_destination(request: AssistantRequest, lane: str, *, extended: bool) -> AssistantRequest:
    from agents.conversation_memory import ConversationMemory
    from agents.user_handoff import classify_a06_message, prepare_user_handoff

    message = request.message
    start, prefix, followup = _destination_prefix(message, extended=extended)
    if extended and not followup:
        return request
    if _CONFLICTING_ROUTE.search(message, start):
        return request
    parsed = _parse_destination(message, start, followup=followup)
    bare_station = _parse_bare_station(message) if parsed is None and not extended else None
    if bare_station:
        query, start, end = bare_station
        prefix = message[:start]
        parsed = query, "까지", end
    if parsed is None:
        # The old station rule also accepted a route clause inside a longer request.
        # Keep that behavior only where the original question already requested a route.
        if extended or lane != "supervisor":
            return request
        original_intent = prepare_user_handoff(message, ConversationMemory())
        if original_intent is None or original_intent.intent != "route":
            return request
        matches = list(_LEGACY_STATION_CLAUSE.finditer(message, start))
        if len(matches) != 1:
            return request
        match = matches[0]
        if (_BARE_LIST_ITEM.fullmatch(message, start, match.start())
                or _OTHER_ENDPOINT.search(message, start, match.start())
                or _OTHER_ENDPOINT.search(message, match.end())):
            return request
        words = match["place"].split()
        query = " ".join(words)
        if not _valid_place(words, query):
            return request
        prefix = message[:match.start("place")]
        parsed = query, match["particle"], match.end("particle")

    query, particle, end = parsed
    replacement = "목적지" + ("로" if particle == "으로" else particle)
    suffix = message[end:]
    if message[end - 1].isspace():
        replacement += message[end - 1]
    elif suffix and suffix[0] != "요" and "가" <= suffix[0] <= "힣":
        replacement += " "
    redacted = _DEICTIC_DEPARTURE.sub(r"\1", prefix) + replacement + suffix
    if query in " ".join(redacted.split()) or classify_a06_message(redacted) != "supervisor":
        return request
    intent = prepare_user_handoff(redacted, ConversationMemory())
    if intent is None or intent.intent != "route":
        return request
    if bare_station:
        request = BareStationReturnRequest.model_validate(request, from_attributes=True)
    return request.model_copy(update={
        "message": redacted,
        "context": request.context.model_copy(update={"destination": PlaceEndpoint(query=query), "route_request_id": None}),
    })


def destination_key(run_id: str) -> str:
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ValueError("invalid run_id")
    return f"{DESTINATION_KEY_PREFIX}{run_id}"


class AssistantDestinationStore:
    """Bounded Redis adapter for temporary per-run destination payloads."""

    def __init__(self, redis: DestinationRedis) -> None:
        self.redis = redis

    def save(self, run_id: str, destination: PlaceEndpoint) -> None:
        validated = PlaceEndpoint.model_validate(destination)
        payload = validated.model_dump(exclude_none=True)
        self.redis.set(
            destination_key(run_id),
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            ex=DESTINATION_TTL_SECONDS,
        )

    def load(self, run_id: str) -> PlaceEndpoint | None:
        raw = self.redis.get(destination_key(run_id))
        if raw is None:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) - _ALLOWED_KEYS:
            raise ValueError("invalid stored destination")
        return PlaceEndpoint.model_validate(data)

    def delete(self, run_id: str) -> None:
        delete_fn = getattr(self.redis, "delete", None)
        if callable(delete_fn):
            delete_fn(destination_key(run_id))


def _redis_url() -> str | None:
    url = os.environ.get("REDIS_URL", "").strip()
    return url or None


def save_destination(run_id: str, destination: PlaceEndpoint) -> None:
    """Persist temporary destination in Redis; fail closed if unavailable."""
    url = _redis_url()
    if url is None:
        raise assistant.unavailable()
    client = None
    try:
        client = Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
        AssistantDestinationStore(client).save(run_id, destination)
    except (RedisError, ValueError, TypeError):
        raise assistant.unavailable() from None
    finally:
        if client is not None:
            client.close()


def load_destination(run_id: str) -> PlaceEndpoint | None:
    """Read temporary destination for an actively claimed run."""
    url = _redis_url()
    if url is None:
        return None
    client = None
    try:
        client = Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
        return AssistantDestinationStore(client).load(run_id)
    except (RedisError, ValueError, TypeError, json.JSONDecodeError):
        return None
    finally:
        if client is not None:
            client.close()


def delete_destination(run_id: str) -> None:
    """Best-effort removal of temporary destination after linking or completion."""
    url = _redis_url()
    if url is None:
        return
    client = None
    try:
        client = Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
        AssistantDestinationStore(client).delete(run_id)
    except (RedisError, ValueError, TypeError):
        pass
    finally:
        if client is not None:
            client.close()
