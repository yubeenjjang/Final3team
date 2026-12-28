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
_LEADING_TRANSPORT = re.compile(_TRANSPORT + r"[ \t]+")
# Prefer the shorter place span so a particle or travel verb stays outside it.
_DESTINATION_CLAUSE = re.compile(
    r"(?P<place>[가-힣0-9]{1,100}?(?:[ \t]+[가-힣0-9]{1,100}?){0,2}?)"
    r"(?P<particle>\((?:으로|까지|로|에)\)|으로|까지|로|에)?"
    r"(?:[ \t]+(?:" + _TRANSPORT + r"[ \t]+)?(?P<travel>"
    r"(?:가는\s*(?:길|방법)|귀가\s*(?:길|경로)|길찾기)(?:을|를)?"
    r"(?:\s*(?:좀\s*)?(?:알려\s*(?:줘요?|주세요)|안내해\s*(?:줘요?|주세요)))?"
    r"|어떻게\s*가(?:요|나요|면\s*돼요?)?"
    r"|가려면\s*어떻게\s*(?:해요?|가요?)"
    r"|(?:가고|귀가하고)\s*싶(?:어요?|습니다)"
    r"|갈\s*거(?:야|예요)|갈래요?|가려고\s*해요?|가야\s*해요?))?[ \t]*(?:[.?!]+[ \t]*)?"
)
_REGION = re.compile(
    r"서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주"
    r"|경기도|강원(?:특별자치)?도|제주(?:특별자치)?도|(?:충청|전라|경상)[남북]도|전북특별자치도"
    r"|[가-힣]{2,}(?:시|군|구|읍|면|동)"
)
_VAGUE_PLACE = re.compile(
    r"(?:우리|내|제|저희)?(?:집|숙소|호텔|회사|학교|직장|친구)(?:앞|근처|옆)?"
    r"|여기|거기|저기|이쪽|그쪽|저쪽|이곳|그곳|저곳|목적지|어디|가까운곳|아무데나"
    r"|지금|바로|빨리|같이|그냥|혼자|전화|화장실|주차장|날씨|동행|시설|근처|바다"
    r"|버스|지하철|[0-9]+호선|전철|기차|택시|자동차|차|도보|자전거|대중교통|길|도로|경로|빠른길|덜붐비는길"
)
_UNSCOPED_LANDMARKS = {"시청", "구청", "공항", "터미널", "정류장"}
_UNSAFE_PLACE = re.compile(
    r"축제|행사|페스티벌|에서|부터|출발|경유|또는|말고|그리고|역(?:과|이랑|이나|하고)|(?:이랑|이나|한테|에게|께)$"
)
_EMERGENCY = re.compile(r"긴급|응급|구급차|살려\s*줘|119|112")


def _destination_start(message: str) -> int:
    start = len(message) - len(message.lstrip())
    after_festival = _AFTER_FESTIVAL.match(message, start)
    if after_festival and not _UNSAFE_PLACE.search((after_festival["name"] or "").strip()):
        start = after_festival.end()
        # A named festival can be followed by a generic homeward question and
        # an explicit clarification of the same festival origin.
        home = _HOME_QUESTION.match(message, start)
        if home and _FESTIVAL_ORIGIN.match(message, home.end()):
            start = home.end()
    for prefix in (_FESTIVAL_ORIGIN, _LEADING_TRANSPORT):
        if match := prefix.match(message, start):
            start = match.end()
    return start


def with_inferred_destination(request: AssistantRequest) -> AssistantRequest:
    if request.context.destination is not None or request.context.route_request_id:
        return request
    from agents.conversation_memory import ConversationMemory
    from agents.user_handoff import classify_a06_message, prepare_user_handoff

    message = request.message
    if classify_a06_message(message) == "emergency" or _EMERGENCY.search(message):
        return request
    match = _DESTINATION_CLAUSE.fullmatch(message, _destination_start(message))
    if match is None:
        return request
    particle = (match["particle"] or "").strip("()")
    if not match["travel"] and particle not in {"까지", "으로", "로"}:
        return request
    words = match["place"].split()
    query = " ".join(words)
    if (not 2 <= len(query) <= 100 or not re.search(r"[가-힣]", query) or _UNSAFE_PLACE.search(query)
            or _VAGUE_PLACE.fullmatch("".join(words)) or _VAGUE_PLACE.fullmatch(words[-1])
            or query in _UNSCOPED_LANDMARKS
            or any(not _REGION.fullmatch(word) for word in words[:-1])):
        return request
    # A longer name ending in 대로 can be a road or a place followed by 로.
    if particle == "로" and words[-1].endswith("대") and len(words[-1]) > 2:
        return request

    replacement = "목적지" + ("로" if particle == "으로" else particle)
    end = match.end("particle") if particle else match.end("place")
    redacted = message[:match.start("place")] + replacement + message[end:]
    if query in redacted or classify_a06_message(redacted) != "supervisor":
        return request
    intent = prepare_user_handoff(redacted, ConversationMemory())
    if intent is None or intent.intent != "route":
        return request
    return request.model_copy(update={
        "message": redacted,
        "context": request.context.model_copy(update={"destination": PlaceEndpoint(query=query)}),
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
