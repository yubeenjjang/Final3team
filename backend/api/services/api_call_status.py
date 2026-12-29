"""Store recent provider results without affecting the serving path."""

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Literal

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
local next_rec = cjson.decode(ARGV[2])
if previous then
    local decoded, record = pcall(cjson.decode, previous)
    if decoded and type(record) == 'table' then
        if type(record.checked_epoch) == 'number' and record.checked_epoch > tonumber(ARGV[1]) then
            return 0
        end
        if next_rec.status ~= 'success' and next_rec.last_success_at == nil then
            if type(record.last_success_at) == 'string' then
                next_rec.last_success_at = record.last_success_at
            elseif record.status == 'success' and type(record.checked_at) == 'string' then
                next_rec.last_success_at = record.checked_at
            end
        end
    end
end
redis.call('SET', KEYS[1], cjson.encode(next_rec), 'EX', ARGV[3])
return 1
"""


def _key(provider: str) -> str:
    return f"noldaga:integration:result:{provider}"


def _write_args(
    provider: str,
    status: CallResult,
    checked_at: datetime,
    *,
    error_code: str | None = None,
    error_summary: str | None = None,
    cooldown_until: datetime | None = None,
) -> tuple[str, str, str, int]:
    epoch = checked_at.timestamp()
    payload: dict[str, Any] = {
        "status": status,
        "checked_at": checked_at.isoformat(),
        "checked_epoch": epoch,
    }
    if status == "success":
        payload["last_success_at"] = checked_at.isoformat()
    if error_code:
        payload["error_code"] = error_code
    if error_summary:
        payload["error_summary"] = error_summary
    if cooldown_until is not None:
        payload["cooldown_until"] = cooldown_until.isoformat()
    return _key(provider), str(epoch), json.dumps(payload), _TTL


async def record_result(
    provider: str,
    status: CallResult,
    *,
    checked_at: datetime | None = None,
    error_code: str | None = None,
    error_summary: str | None = None,
    cooldown_until: datetime | None = None,
) -> None:
    url = configured_url()
    if not url:
        return
    checked_at = checked_at or datetime.now(timezone.utc)
    try:
        async with asyncio.timeout(_TIMEOUT):
            async with AsyncRedis.from_url(url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT) as client:
                await client.eval(
                    _STORE_LATEST, 1,
                    *_write_args(
                        provider, status, checked_at,
                        error_code=error_code, error_summary=error_summary, cooldown_until=cooldown_until,
                    ),
                )
    except (RedisError, OSError, TimeoutError, ValueError):
        return


def record_sync_result(
    provider: str,
    status: CallResult,
    *,
    checked_at: datetime | None = None,
    error_code: str | None = None,
    error_summary: str | None = None,
    cooldown_until: datetime | None = None,
) -> None:
    url = configured_url()
    if not url:
        return
    checked_at = checked_at or datetime.now(timezone.utc)
    try:
        with Redis.from_url(
            url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT, retry=Retry(NoBackoff(), 0),
        ) as client:
            client.eval(
                _STORE_LATEST, 1,
                *_write_args(
                    provider, status, checked_at,
                    error_code=error_code, error_summary=error_summary, cooldown_until=cooldown_until,
                ),
            )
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


def _parse_iso(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo is not None else None
    except ValueError:
        return None


def read_detailed_results() -> dict[str, dict[str, Any]]:
    url = configured_url()
    if not url:
        return {}
    with Redis.from_url(
        url, socket_connect_timeout=_TIMEOUT, socket_timeout=_TIMEOUT, retry=Retry(NoBackoff(), 0),
    ) as client:
        values = client.mget([_key(provider) for provider in TRACKED])
    results: dict[str, dict[str, Any]] = {}
    for provider, value in zip(TRACKED, values, strict=True):
        if value is None:
            continue
        try:
            record = json.loads(value)
            status = record["status"]
            checked_at = _parse_iso(record.get("checked_at"))
            if status in ("success", "partial", "failed") and checked_at is not None:
                results[provider] = {
                    "status": status,
                    "checked_at": checked_at,
                    "last_success_at": _parse_iso(record.get("last_success_at")) or (
                        checked_at if status == "success" else None
                    ),
                    "error_code": record.get("error_code") if isinstance(record.get("error_code"), str) else None,
                    "error_summary": record.get("error_summary") if isinstance(record.get("error_summary"), str) else None,
                    "cooldown_until": _parse_iso(record.get("cooldown_until")),
                }
        except (KeyError, TypeError, ValueError):
            continue
    return results


def read_results() -> dict[str, tuple[CallResult, datetime]]:
    return {
        provider: (entry["status"], entry["checked_at"])
        for provider, entry in read_detailed_results().items()
    }


_DEFAULT_READ_RESULTS = read_results
