"""Small, bounded Redis connectivity probe shared by API health checks."""

import os
from functools import lru_cache

from redis.asyncio import Redis


def configured_url() -> str | None:
    return os.environ.get("REDIS_URL") or None


@lru_cache(maxsize=1)
def get_redis() -> Redis | None:
    """Return the per-worker async Redis client used by bounded route state."""
    url = configured_url()
    return Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1) if url else None


async def ping() -> bool:
    url = configured_url()
    if url is None:
        raise ValueError("REDIS_URL is not configured")
    client = Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
    try:
        return bool(await client.ping())
    finally:
        await client.aclose()
