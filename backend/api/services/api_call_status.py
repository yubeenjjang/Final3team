"""Store recent provider results without affecting the serving path."""

import json
from datetime import datetime, timezone
from typing import Literal

from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.exceptions import RedisError

from shared.redis import configured_url

CallResult = Literal["success", "partial", "failed"]
TRACKED = ("seoul_crowd", "seoul_road", "seoul_incident")
_TIMEOUT = 0.2
_TTL = 7 * 24 * 60 * 60


def _key(provider: str) -> str:
    return f"noldaga:integration:result:{provider}"


async def record_result(provider: str, status: CallResult, *, checked_at: datetime | None = None) -> None:
    url = configured_url()
    if not url:
        return
    checked_at = checked_at or datetime.now(timezone.utc)
    try:
        async with AsyncRedis.from_url(url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT) as client:
            await client.set(_key(provider), json.dumps({
                "status": status, "checked_at": checked_at.isoformat(),
            }), ex=_TTL)
    except (RedisError, OSError, ValueError):
        return


def read_results() -> dict[str, tuple[CallResult, datetime]]:
    url = configured_url()
    if not url:
        return {}
    with Redis.from_url(url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT) as client:
        values = client.mget([_key(provider) for provider in TRACKED])
    results = {}
    for provider, value in zip(TRACKED, values, strict=True):
        if value is None:
            continue
        try:
            record = json.loads(value)
            status = record["status"]
            checked_at = datetime.fromisoformat(record["checked_at"])
            if status in ("success", "partial", "failed") and checked_at.tzinfo is not None:
                results[provider] = (status, checked_at)
        except (KeyError, TypeError, ValueError):
            continue
    return results
