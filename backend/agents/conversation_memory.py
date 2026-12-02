"""Small, allowlisted conversation context for W26.

Callers must authorize conversation_id before loading or saving this state.
No messages, tool responses, route bodies, or credentials belong here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Mapping, Protocol


TTL_SECONDS = 7 * 24 * 60 * 60
_CONVERSATION_ID = re.compile(r"cv_[0-9A-Za-z]{6,26}\Z")
_FESTIVAL_ID = re.compile(r"fst_[0-9A-Za-z]{6,26}\Z")
_REGION = re.compile(r"[A-Z]{2,20}\Z")
_STATUSES = {"ongoing", "upcoming", "ended"}
_CONTEXT_KEYS = {"region", "date_from", "date_to", "status"}
_FLAG_KEYS = {"crowd_supported", "route_supported", "official_notice_supported"}


@dataclass(frozen=True)
class ConversationMemory:
    festival_id: str | None = None
    context: dict[str, str] = field(default_factory=dict)
    capability_flags: dict[str, bool] = field(default_factory=dict)


def _context(values: Mapping[str, object]) -> dict[str, str]:
    if set(values) - _CONTEXT_KEYS:
        raise ValueError("unsupported conversation context")
    result: dict[str, str] = {}
    for key, value in values.items():
        if not isinstance(value, str):
            raise ValueError("invalid conversation context")
        if key == "region" and not _REGION.fullmatch(value):
            raise ValueError("invalid region")
        if key in {"date_from", "date_to"}:
            if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
                raise ValueError("invalid date")
        if key == "status" and (not value or set(value.split(",")) - _STATUSES):
            raise ValueError("invalid status")
        result[key] = value
    return result


def _flags(values: Mapping[str, object]) -> dict[str, bool]:
    if set(values) - _FLAG_KEYS or any(type(value) is not bool for value in values.values()):
        raise ValueError("invalid capability flags")
    return dict(values)


def advance_memory(
    previous: ConversationMemory, *, festival_id: str | None = None,
    explicit_context: Mapping[str, object] | None = None,
    capability_flags: Mapping[str, object] | None = None,
) -> ConversationMemory:
    """Apply only explicit, validated values; changing festival clears old scope."""
    if festival_id is not None and not _FESTIVAL_ID.fullmatch(festival_id):
        raise ValueError("invalid festival_id")
    changed = festival_id is not None and festival_id != previous.festival_id
    current_id = festival_id if festival_id is not None else previous.festival_id
    context = {} if changed else _context(previous.context)
    flags = {} if changed else _flags(previous.capability_flags)
    if explicit_context is not None:
        context.update(_context(explicit_context))
    if capability_flags is not None:
        flags.update(_flags(capability_flags))
    return ConversationMemory(current_id, context, flags)


class RedisLike(Protocol):
    def get(self, key: str) -> bytes | str | None: ...
    def set(self, key: str, value: str, *, ex: int) -> object: ...


class ConversationMemoryStore:
    """Redis adapter; authorization belongs to the A06 conversation boundary."""

    def __init__(self, redis: RedisLike) -> None:
        self.redis = redis

    @staticmethod
    def _key(conversation_id: str) -> str:
        if not _CONVERSATION_ID.fullmatch(conversation_id):
            raise ValueError("invalid conversation_id")
        return f"assistant:memory:{conversation_id}"

    def load(self, conversation_id: str) -> ConversationMemory:
        raw = self.redis.get(self._key(conversation_id))
        if raw is None:
            return ConversationMemory()
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"festival_id", "context", "capability_flags"}:
            raise ValueError("invalid stored conversation memory")
        return advance_memory(
            ConversationMemory(), festival_id=data["festival_id"],
            explicit_context=data["context"], capability_flags=data["capability_flags"],
        )

    def save(self, conversation_id: str, state: ConversationMemory) -> None:
        checked = advance_memory(ConversationMemory(), festival_id=state.festival_id,
                                 explicit_context=state.context,
                                 capability_flags=state.capability_flags)
        self.redis.set(self._key(conversation_id), json.dumps({
            "festival_id": checked.festival_id, "context": checked.context,
            "capability_flags": checked.capability_flags,
        }, separators=(",", ":")), ex=TTL_SECONDS)


def resolve_festival_id(store: ConversationMemoryStore, conversation_id: str,
                        explicit_festival_id: str | None, *, save_selection: bool) -> str | None:
    """Resolve an authorized A06 run's selection; never infer it from chat text."""
    previous = store.load(conversation_id)
    if explicit_festival_id is None:
        return previous.festival_id
    state = advance_memory(previous, festival_id=explicit_festival_id)
    if save_selection:
        store.save(conversation_id, state)
    return explicit_festival_id
