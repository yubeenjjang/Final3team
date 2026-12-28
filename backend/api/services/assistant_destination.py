"""Temporary Redis storage for raw A06 return-route destinations.

Destinations live only under ``assistant:destination:{run_id}`` with a 10-minute
TTL and are deleted after A04 acceptance/linking or when the run terminates.
Raw destination values must never be persisted to PostgreSQL or logged.
"""

from __future__ import annotations

import json
import os
import re
from typing import Protocol

from redis import Redis
from redis.exceptions import RedisError

from api.schemas.assistant import AssistantRequest, RUN_ID_PATTERN
from api.schemas.routes import PlaceEndpoint
from api.services import assistant

DESTINATION_KEY_PREFIX = "assistant:destination:"
DESTINATION_TTL_SECONDS = int(assistant.TOKEN_TTL.total_seconds())
_RUN_ID = re.compile(RUN_ID_PATTERN)
_ALLOWED_KEYS = frozenset({"type", "query", "lat", "lng"})


class DestinationRedis(Protocol):
    def get(self, key: str) -> bytes | str | None: ...
    def set(self, key: str, value: str, *, ex: int) -> object: ...
    def delete(self, *keys: str) -> object: ...


_AFTER_FESTIVAL = re.compile(
    r"(?P<name>[가-힣0-9][가-힣0-9 \t]{0,79}?)?(?:축제|페스티벌|행사)(?:가|이|에서)?"
    r"[ \t]*(?:끝나고|끝나면|이후|마치고)[, \t]+"
)
_HOME_QUESTION = re.compile(r"집에 가는 (?:길|방법)(?:을)? 알려\s*줘[.!?]+[ \t]*")
_FESTIVAL_ORIGIN = re.compile(r"(?:축제(?:장|\s*주소)?에서|행사장에서|여기서)[, \t]+")
_TRANSPORT = r"(?:버스|지하철|전철|기차|택시|자동차|차|도보|자전거|대중교통)(?:으)?로"
_LEADING_MODIFIER = re.compile(
    r"(?:지금|이제|오늘\s*밤(?:에)?|오늘|내일|모레|밤에|아침에|저녁에|빨리|어서|바로|일단|먼저|"
    r"혼자|같이|그냥|좀|혹시|그러면|그리고|가능하면|마지막으로|개인적으로|"
    r"(?:친구|부모님|가족|엄마|아빠|형|동생|일행|동료)(?:이?랑|와|과|하고)|"
    r"막차로|덜\s*붐비는\s*길로|빠른\s*길로|" + _TRANSPORT + r")[, \t]+"
)
# Prefer the shorter place span so a particle or travel verb stays outside it.
_DESTINATION_CLAUSE = re.compile(
    r"(?P<place>[가-힣0-9]{1,100}?(?:[ \t]+[가-힣0-9]{1,100}?){0,2}?)"
    r"(?P<particle>\((?:으로|까지|로|에)\)|으로|까지|로|에)?"
    r"(?:[ \t]+(?:" + _TRANSPORT + r"[ \t]+)?(?P<travel>"
    r"(?:(?:가는|돌아가는|귀가하는)\s*(?:길|방법)|귀가\s*(?:길|경로)|길찾기)(?:을|를)?"
    r"(?:\s*(?:좀\s*)?(?:알려\s*(?:줘요?|주세요)|안내해\s*(?:줘요?|주세요)))?"
    r"|어떻게\s*가(?:요|나요|면\s*돼요?)?"
    r"|가려면\s*어떻게\s*(?:해요?|가요?)"
    r"|(?:가고|돌아가고|귀가하고)\s*싶(?:어요?|습니다)"
    r"|갈\s*거(?:야|예요)|갈래요?|가려고\s*해요?|가야\s*해요?))?[ \t]*(?:[.?!]+[ \t]*)?"
)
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
    r"|입구|출구|정문|매표소"
)
_UNSCOPED_LANDMARKS = {"시청", "구청", "공항", "터미널", "정류장"}
_UNSAFE_PLACE = re.compile(
    r"축제|행사|페스티벌|에서|부터|출발|경유|또는|말고|그리고|역(?:과|이랑|이나|하고)|(?:이랑|이나|한테|에게|께)$"
)
_EMERGENCY = re.compile(r"긴급|응급|구급차|살려\s*줘|119|112")
_CONFLICTING_ROUTE = re.compile(
    r"(?:에서|부터|(?:역|시청|공항|터미널)서)(?![가-힣0-9])|출발|경유|말고|또는|그리고"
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
_ROAD_NAMES = {"을지로", "충무로", "퇴계로"}


def _destination_start(message: str) -> int:
    start = len(message) - len(message.lstrip())
    while match := _LEADING_MODIFIER.match(message, start):
        start = match.end()
    after_festival = _AFTER_FESTIVAL.match(message, start)
    if after_festival and not _UNSAFE_PLACE.search((after_festival["name"] or "").strip()):
        start = after_festival.end()
        # A named festival can be followed by a generic homeward question and
        # an explicit clarification of the same festival origin.
        home = _HOME_QUESTION.match(message, start)
        if home and _FESTIVAL_ORIGIN.match(message, home.end()):
            start = home.end()
    if origin := _FESTIVAL_ORIGIN.match(message, start):
        start = origin.end()
    while match := _LEADING_MODIFIER.match(message, start):
        start = match.end()
    return start


def _valid_place(words: list[str], query: str) -> bool:
    return (
        2 <= len(query) <= 100 and bool(re.search(r"[가-힣]", query)) and not _UNSAFE_PLACE.search(query)
        and not _VAGUE_PLACE.fullmatch("".join(words)) and not _VAGUE_PLACE.fullmatch(words[-1])
        and query not in _UNSCOPED_LANDMARKS and not _BROAD_REGION.fullmatch(words[-1])
        and all(_REGION.fullmatch(word) for word in words[:-1])
    )


def _ro_belongs_to_place(word: str) -> bool:
    # Hangul syllables encode no final consonant as 0 and ㄹ as 8.
    last = word[-1]
    return word + "로" in _ROAD_NAMES or ("가" <= last <= "힣" and (ord(last) - ord("가")) % 28 not in {0, 8})


def _place_from_clause(match: re.Match[str]) -> tuple[str, str] | None:
    words = match["place"].split()
    particle = (match["particle"] or "").strip("()")
    if not match["travel"] and particle not in {"까지", "으로", "로"}:
        return None
    if match["particle"] == "로":
        # Unmarked '대로' can be a street or a longer place followed by 조사 '로'.
        if words[-1].endswith("대") and words[-1] not in {"홍대", "해운대"}:
            return None
        if _ro_belongs_to_place(words[-1]):
            words[-1] += "로"
            particle = "" if match["travel"] else "로"
    query = " ".join(words)
    return (query, particle) if _valid_place(words, query) else None


def with_inferred_destination(request: AssistantRequest) -> AssistantRequest:
    if request.context.destination is not None:
        return request
    from agents.conversation_memory import ConversationMemory
    from agents.user_handoff import classify_a06_message, prepare_user_handoff

    message = request.message
    if classify_a06_message(message) == "emergency" or _EMERGENCY.search(message):
        return request
    start = _destination_start(message)
    if _CONFLICTING_ROUTE.search(message, start):
        return request
    match = _DESTINATION_CLAUSE.fullmatch(message, start)
    place = _place_from_clause(match) if match else None
    if place is None:
        # The old station rule also accepted a route clause inside a longer request.
        # Keep that behavior only where the original question already requested a route.
        if classify_a06_message(message) != "supervisor":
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
        place = query, match["particle"]

    query, particle = place
    replacement = "목적지" + ("로" if particle == "으로" else particle)
    end = match.end("particle") if match["particle"] else match.end("place")
    redacted = message[:match.start("place")] + replacement + message[end:]
    if query in " ".join(redacted.split()) or classify_a06_message(redacted) != "supervisor":
        return request
    intent = prepare_user_handoff(redacted, ConversationMemory())
    if intent is None or intent.intent != "route":
        return request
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
