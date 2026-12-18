"""Store recent provider results without affecting the serving path."""

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Literal

from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from shared.redis import configured_url

CallResult = Literal["success", "partial", "failed"]
TRACKED = (
    "tmap", "kakao_mobility", "kakao_places", "seoul_crowd", "seoul_road",
    "seoul_incident", "utic", "seoul_bus", "seoul_elevator", "seoul_subway",
    "tago", "bus_crowd", "kma", "visit_forecast", "openai",
)
_TIMEOUT = 0.2
_TTL = 7 * 24 * 60 * 60
# A slower write must not replace the outcome of a newer request.
_STORE_LATEST = """
local previous = redis.call('GET', KEYS[1])
if previous then
    local decoded, record = pcall(cjson.decode, previous)
    if decoded and type(record) == 'table' and type(record.checked_epoch) == 'number'
        and record.checked_epoch > tonumber(ARGV[1]) then
        return 0
    end
end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
return 1
"""


def _key(provider: str) -> str:
    return f"noldaga:integration:result:{provider}"


def _write_args(provider: str, status: CallResult, checked_at: datetime) -> tuple[str, str, str, int]:
    epoch = checked_at.timestamp()
    return _key(provider), str(epoch), json.dumps({
        "status": status, "checked_at": checked_at.isoformat(), "checked_epoch": epoch,
    }), _TTL


async def record_result(provider: str, status: CallResult, *, checked_at: datetime | None = None) -> None:
    url = configured_url()
    if not url:
        return
    checked_at = checked_at or datetime.now(timezone.utc)
    try:
        async with asyncio.timeout(_TIMEOUT):
            async with AsyncRedis.from_url(url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT) as client:
                await client.eval(_STORE_LATEST, 1, *_write_args(provider, status, checked_at))
    except (RedisError, OSError, TimeoutError, ValueError):
        return


def record_sync_result(provider: str, status: CallResult, *, checked_at: datetime | None = None) -> None:
    url = configured_url()
    if not url:
        return
    checked_at = checked_at or datetime.now(timezone.utc)
    try:
        with Redis.from_url(
            url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT, retry=Retry(NoBackoff(), 0),
        ) as client:
            client.eval(_STORE_LATEST, 1, *_write_args(provider, status, checked_at))
    except (RedisError, OSError, ValueError):
        return


@contextmanager
def observe_sync_call(provider: str) -> Iterator[None]:
    try:
        yield
    except Exception:
        record_sync_result(provider, "failed")
        raise
    else:
        record_sync_result(provider, "success")


def read_results() -> dict[str, tuple[CallResult, datetime]]:
    url = configured_url()
    if not url:
        return {}
    with Redis.from_url(
        url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT, retry=Retry(NoBackoff(), 0),
    ) as client:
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
