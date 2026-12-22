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


_STATION_DESTINATION = re.compile(
    r"(?<![가-힣0-9])([가-힣0-9]{1,28}역)(?:으)?로\s*(?:갈|가고|가려|가야|가요|가려고|가는|이동)"
)


def with_inferred_destination(request: AssistantRequest) -> AssistantRequest:
    if request.context.destination is not None or request.context.route_request_id:
        return request
    from agents.conversation_memory import ConversationMemory
    from agents.user_handoff import classify_a06_message, prepare_user_handoff

    if classify_a06_message(request.message) != "supervisor":
        return request
    intent = prepare_user_handoff(request.message, ConversationMemory())
    if intent is None or intent.intent != "route":
        return request
    matches = list(_STATION_DESTINATION.finditer(request.message))
    if len(matches) != 1:
        return request
    match = matches[0]
    destination = PlaceEndpoint(type="place", query=match[1])
    start, end = match.span(1)
    return request.model_copy(update={
        "message": request.message[:start] + "목적지" + request.message[end:],
        "context": request.context.model_copy(update={"destination": destination}),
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
