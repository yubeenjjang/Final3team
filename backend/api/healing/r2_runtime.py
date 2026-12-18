"""Redis 기반 R2(bounded_queue_adjust) 런타임 토글 및 다중 프로세스 동시성·대기열 제어.

설계 및 STEP 2 보완 기준:
1. 정책 최대 적용 시간(`expires_at`)과 안전 TTL(`POLICY_ACTIVE_TTL = max_minutes + 60s`, API_설계문서 §8-4 ⑥)의 정합성:
   - **집행 시계(`expires_at_ms`)**: 모든 게이트 Lua(`_ACQUIRE_OR_ENQUEUE_LUA`, `_POLL_PROMOTE_LUA`)와 `get_active_r2_toggle()`은
     `now_ms >= expires_at_ms`가 되는 즉시 R2 제어를 중단(`BYPASS` / `None`)하므로 실제 조치 적용 시간은 정책 상한(`max_minutes`)을
     단 1ms도 초과하지 않는다.
   - **감사·정합성 안전 TTL(`+60s`)**: Redis 물리 키는 `expires_at` 이후 최대 60초 동안만 만료된 메타데이터로 남아
     실행기 지연·재시작 시 `get_r2_toggle_record()`로 만료 사실을 확인·정리할 수 있게 하며, 실행기가 영구 중단되어도 60초 뒤 자동 소멸한다.
2. 슬롯 임대(`DEFAULT_LEASE_TTL_MS = 12,000ms`) 초과 요청 안전성:
   - `RealRouteService._fetch_tmap`은 `asyncio.shield(flight)`(`_FLIGHT_LIMIT_S = 12s`)와 공유 이벤트 루프 지연 등으로
     간헐적으로 12초를 넘길 수 있다. 살아 있는 프로세스의 실행 중 요청이 임대 만료로 조기 퇴거되어 동시성 상한이 깨지지 않도록
     백그라운드 하트비트(`_RENEW_LEASE_LUA`, 기본 `lease_ttl / 3` 간격)가 `expires_at` 이내에서 임대를 자동 연장한다.
   - 프로세스가 크래시하면 하트비트가 멈추므로 `lease_ttl_ms` 경과 후 슬롯이 자동 회수된다.
3. Redis 일시 장애 시 보호 기능 유지(로컬 폴백 게이트):
   - R2가 켜진 적 없는 평상시 Redis 장애는 기존 귀갓길 동작을 100% 보존(무제한 통과)한다.
   - 반면 R2 활성 상태를 관측한 뒤(`expires_at` 이내) Redis 연결이 끊기면, 보호 기능을 완전히 해제하지 않고
     마지막으로 확인한 R2 한도를 프로세스 로컬 폴백 게이트(`_LocalFallbackLimiter`: `max_concurrency`, `queue_max`, `queue_timeout_s`)로
     `expires_at`까지 유지해 과부하 보호 공백을 방지한다.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import math
import os
from time import time
from typing import Any, Literal
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError

from api.errors import ApiError
from api.healing import metrics as route_metrics
from api.healing.policy import (
    DEFAULT_MAX_MINUTES,
    DEFAULT_R2_MAX_CONCURRENCY,
    DEFAULT_R2_QUEUE_MAX,
    POLICY_VERSION,
)

logger = logging.getLogger(__name__)

ACTIVE_ACTION_KEY = "policy:route:active"
R2_KEY_PREFIX = "policy:route:r2"
POLICY_ACTIVE_SAFETY_MARGIN_S = 60
DEFAULT_QUEUE_TIMEOUT_S = 2.0
DEFAULT_LEASE_TTL_MS = 12_000
DEFAULT_POLL_INTERVAL_S = 0.025
ROUTE_OVERLOADED_CODE = "ROUTE_OVERLOADED"
ROUTE_OVERLOADED_MESSAGE = "경로 요청이 많아요. 잠시 후 다시 시도해 주세요."
ROUTE_QUEUE_TIMEOUT_CODE = "ROUTE_QUEUE_TIMEOUT"
ROUTE_QUEUE_TIMEOUT_MESSAGE = "내부 대기열 대기 시간이 초과됐어요. 잠시 후 다시 시도해 주세요."


class R2ToggleConflictError(RuntimeError):
    """다른 유효한 복구 시도가 이미 `policy:route:active`를 점유하고 있을 때 발생한다."""

    def __init__(self, active_attempt_id: str | None) -> None:
        super().__init__("다른 복구 시도의 R2 조치가 이미 활성 상태입니다.")
        self.active_attempt_id = active_attempt_id


class R2QueueTimeoutError(TimeoutError):
    """R2 내부 대기열에서 `queue_timeout_s` 안에 실행 슬롯을 얻지 못했을 때 발생한다."""


@dataclass(frozen=True, slots=True)
class R2ToggleState:
    action: Literal["bounded_queue_adjust"]
    attempt_id: str
    incident_id: str
    policy_version: str
    max_concurrency: int
    queue_max: int
    queue_timeout_s: float
    enabled_at: datetime
    expires_at: datetime

    @property
    def enabled_at_ms(self) -> int:
        return int(round(self.enabled_at.timestamp() * 1000))

    @property
    def expires_at_ms(self) -> int:
        return int(round(self.expires_at.timestamp() * 1000))

    def is_expired(self, *, now: datetime | None = None) -> bool:
        return _utc_now(now) >= self.expires_at

    def to_payload(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "attempt_id": self.attempt_id,
            "incident_id": self.incident_id,
            "policy_version": self.policy_version,
            "max_concurrency": self.max_concurrency,
            "queue_max": self.queue_max,
            "queue_timeout_s": self.queue_timeout_s,
            "enabled_at": self.enabled_at.astimezone(timezone.utc).isoformat(),
            "expires_at": self.expires_at.astimezone(timezone.utc).isoformat(),
            "enabled_at_ms": self.enabled_at_ms,
            "expires_at_ms": self.expires_at_ms,
        }

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> R2ToggleState:
        if data.get("action") != "bounded_queue_adjust":
            raise ValueError("지원하지 않는 활성 조치 형식입니다.")
        attempt_id = data.get("attempt_id")
        incident_id = data.get("incident_id")
        policy_version = data.get("policy_version") or POLICY_VERSION
        max_concurrency = data.get("max_concurrency")
        queue_max = data.get("queue_max")
        queue_timeout_s = data.get("queue_timeout_s", DEFAULT_QUEUE_TIMEOUT_S)
        enabled_raw = data.get("enabled_at")
        expires_raw = data.get("expires_at")
        if (
            not isinstance(attempt_id, str)
            or not attempt_id
            or not isinstance(incident_id, str)
            or not incident_id
            or not isinstance(policy_version, str)
            or type(max_concurrency) is not int
            or max_concurrency < 1
            or type(queue_max) is not int
            or queue_max < 0
            or type(queue_timeout_s) not in (int, float)
            or not math.isfinite(queue_timeout_s)
            or float(queue_timeout_s) <= 0
            or not isinstance(enabled_raw, str)
            or not isinstance(expires_raw, str)
        ):
            raise ValueError("R2 토글 페이로드 필드가 유효하지 않습니다.")
        enabled_at = datetime.fromisoformat(enabled_raw)
        expires_at = datetime.fromisoformat(expires_raw)
        if enabled_at.tzinfo is None or expires_at.tzinfo is None:
            raise ValueError("R2 토글 시각에는 시간대가 포함되어야 합니다.")
        return cls(
            action="bounded_queue_adjust",
            attempt_id=attempt_id,
            incident_id=incident_id,
            policy_version=policy_version,
            max_concurrency=max_concurrency,
            queue_max=queue_max,
            queue_timeout_s=float(queue_timeout_s),
            enabled_at=enabled_at.astimezone(timezone.utc),
            expires_at=expires_at.astimezone(timezone.utc),
        )


@dataclass(frozen=True, slots=True)
class R2ToggleRecord:
    """`policy:route:active` 저장 레코드(정책 만료 후 `+60s` 안전 TTL 유예 구간 구분용)."""

    state: R2ToggleState
    expired: bool
    redis_ttl_s: int | None = None


@dataclass(frozen=True, slots=True)
class R2ApplyReceipt:
    state: R2ToggleState
    applied: bool
    already_active: bool


@dataclass(frozen=True, slots=True)
class R2DisableReceipt:
    disabled: bool
    reason: Literal["disabled", "already_inactive", "attempt_mismatch"]
    active_attempt_id: str | None = None


@dataclass(frozen=True, slots=True)
class R2ReconcileResult:
    outcome: Literal[
        "noop_inactive",
        "in_sync",
        "adopted_existing_toggle",
        "disabled_orphan_toggle",
        "restored_missing_toggle",
    ]
    attempt_id: str | None = None
    state: R2ToggleState | None = None


# KEYS[1] = policy:route:active
# ARGV[1] = attempt_id, ARGV[2] = now_ms, ARGV[3] = new_json, ARGV[4] = ttl_s
_ENABLE_LUA = """
local raw = redis.call('GET', KEYS[1])
local now_ms = tonumber(ARGV[2])
if raw then
    local ok, existing = pcall(cjson.decode, raw)
    if ok and type(existing) == 'table' then
        local exp = tonumber(existing['expires_at_ms'] or 0)
        if exp > now_ms then
            if existing['attempt_id'] == ARGV[1] then
                return {'SAME', raw}
            end
            return {'CONFLICT', tostring(existing['attempt_id'] or '')}
        end
    end
end
redis.call('SET', KEYS[1], ARGV[3], 'EX', tonumber(ARGV[4]))
return {'APPLIED', ARGV[3]}
"""

# KEYS[1] = policy:route:active
# ARGV[1] = expected_attempt_id ("" for unconditional), ARGV[2] = key_prefix
_DISABLE_LUA = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    if ARGV[1] ~= '' then
        local p = ARGV[2] .. ':' .. ARGV[1]
        redis.call('DEL', p .. ':active', p .. ':waiting', p .. ':exp', p .. ':seq')
    end
    return {'ABSENT', ''}
end
local attempt_id = ''
local ok, existing = pcall(cjson.decode, raw)
if ok and type(existing) == 'table' then
    attempt_id = tostring(existing['attempt_id'] or '')
end
if ARGV[1] ~= '' and attempt_id ~= '' and attempt_id ~= ARGV[1] then
    return {'MISMATCH', attempt_id}
end
redis.call('DEL', KEYS[1])
local target = attempt_id ~= '' and attempt_id or ARGV[1]
if target ~= '' then
    local p = ARGV[2] .. ':' .. target
    redis.call('DEL', p .. ':active', p .. ':waiting', p .. ':exp', p .. ':seq')
end
return {'DISABLED', attempt_id}
"""

# KEYS[1] = policy:route:active
# ARGV[1] = key_prefix, ARGV[2] = token, ARGV[3] = now_ms,
# ARGV[4] = active_lease_ms, ARGV[5] = wait_lease_ms
_ACQUIRE_OR_ENQUEUE_LUA = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return {'BYPASS', 0, ''}
end
local ok, cfg = pcall(cjson.decode, raw)
if not ok or type(cfg) ~= 'table' or cfg['action'] ~= 'bounded_queue_adjust' then
    return {'BYPASS', 0, ''}
end
local now_ms = tonumber(ARGV[3])
local exp_ms = tonumber(cfg['expires_at_ms'] or 0)
if exp_ms <= now_ms then
    return {'BYPASS', 0, ''}
end
local attempt_id = tostring(cfg['attempt_id'] or '')
if attempt_id == '' then
    return {'BYPASS', 0, ''}
end

local max_conc = tonumber(cfg['max_concurrency'] or 1)
local queue_max = tonumber(cfg['queue_max'] or 0)
local timeout_ms = math.floor((tonumber(cfg['queue_timeout_s']) or 2.0) * 1000)
local prefix = ARGV[1] .. ':' .. attempt_id
local active_key = prefix .. ':active'
local wait_key = prefix .. ':waiting'
local exp_key = prefix .. ':exp'
local seq_key = prefix .. ':seq'
local token = ARGV[2]
local key_ttl = math.max(60, math.ceil((exp_ms - now_ms) / 1000) + 60)

redis.call('ZREMRANGEBYSCORE', active_key, '-inf', now_ms)
local expired_waiters = redis.call('ZRANGEBYSCORE', exp_key, '-inf', now_ms)
for _, member in ipairs(expired_waiters) do
    redis.call('ZREM', wait_key, member)
    redis.call('ZREM', exp_key, member)
end

local waiting_count = redis.call('ZCARD', wait_key)
local active_count = redis.call('ZCARD', active_key)

if active_count < max_conc and waiting_count == 0 then
    redis.call('ZADD', active_key, now_ms + tonumber(ARGV[4]), token)
    redis.call('EXPIRE', active_key, key_ttl)
    return {'ACQUIRED', 0, attempt_id, timeout_ms, raw}
end

if waiting_count >= queue_max then
    return {'OVERLOADED', waiting_count, attempt_id, timeout_ms, raw}
end

local order = redis.call('INCR', seq_key)
redis.call('ZADD', wait_key, order, token)
redis.call('ZADD', exp_key, now_ms + tonumber(ARGV[5]), token)
redis.call('EXPIRE', wait_key, key_ttl)
redis.call('EXPIRE', exp_key, key_ttl)
redis.call('EXPIRE', seq_key, key_ttl)
return {'QUEUED', waiting_count + 1, attempt_id, timeout_ms, raw}
"""

# KEYS[1] = policy:route:active
# ARGV[1] = key_prefix, ARGV[2] = attempt_id, ARGV[3] = token,
# ARGV[4] = now_ms, ARGV[5] = active_lease_ms, ARGV[6] = wait_lease_ms
_POLL_PROMOTE_LUA = """
local prefix = ARGV[1] .. ':' .. ARGV[2]
local active_key = prefix .. ':active'
local wait_key = prefix .. ':waiting'
local exp_key = prefix .. ':exp'
local token = ARGV[3]
local now_ms = tonumber(ARGV[4])

local raw = redis.call('GET', KEYS[1])
if not raw then
    redis.call('ZREM', wait_key, token)
    redis.call('ZREM', exp_key, token)
    return {'BYPASS', 0, ''}
end
local ok, cfg = pcall(cjson.decode, raw)
if not ok or type(cfg) ~= 'table' or tostring(cfg['attempt_id'] or '') ~= ARGV[2] then
    redis.call('ZREM', wait_key, token)
    redis.call('ZREM', exp_key, token)
    return {'BYPASS', 0, ''}
end
local exp_ms = tonumber(cfg['expires_at_ms'] or 0)
if exp_ms <= now_ms then
    redis.call('ZREM', wait_key, token)
    redis.call('ZREM', exp_key, token)
    return {'BYPASS', 0, ''}
end

redis.call('ZREMRANGEBYSCORE', active_key, '-inf', now_ms)
local expired_waiters = redis.call('ZRANGEBYSCORE', exp_key, '-inf', now_ms)
for _, member in ipairs(expired_waiters) do
    if member ~= token then
        redis.call('ZREM', wait_key, member)
        redis.call('ZREM', exp_key, member)
    end
end

local rank = redis.call('ZRANK', wait_key, token)
if not rank then
    local seq_key = prefix .. ':seq'
    local order = redis.call('INCR', seq_key)
    redis.call('ZADD', wait_key, order, token)
    rank = redis.call('ZRANK', wait_key, token) or 0
end
redis.call('ZADD', exp_key, now_ms + tonumber(ARGV[6]), token)

local max_conc = tonumber(cfg['max_concurrency'] or 1)
local active_count = redis.call('ZCARD', active_key)
local free_slots = max_conc - active_count
if free_slots > 0 and rank < free_slots then
    redis.call('ZREM', wait_key, token)
    redis.call('ZREM', exp_key, token)
    local key_ttl = math.max(60, math.ceil((exp_ms - now_ms) / 1000) + 60)
    redis.call('ZADD', active_key, now_ms + tonumber(ARGV[5]), token)
    redis.call('EXPIRE', active_key, key_ttl)
    return {'ACQUIRED', redis.call('ZCARD', wait_key), raw}
end
return {'WAITING', redis.call('ZCARD', wait_key), raw}
"""

# KEYS[1] = policy:route:active
# ARGV[1] = key_prefix, ARGV[2] = attempt_id, ARGV[3] = token,
# ARGV[4] = now_ms, ARGV[5] = active_lease_ms
_RENEW_LEASE_LUA = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 0
end
local ok, cfg = pcall(cjson.decode, raw)
if not ok or type(cfg) ~= 'table' or tostring(cfg['attempt_id'] or '') ~= ARGV[2] then
    return 0
end
local now_ms = tonumber(ARGV[4])
local exp_ms = tonumber(cfg['expires_at_ms'] or 0)
if exp_ms <= now_ms then
    return 0
end
local active_key = ARGV[1] .. ':' .. ARGV[2] .. ':active'
local current = redis.call('ZSCORE', active_key, ARGV[3])
if not current then
    return 0
end
local key_ttl = math.max(60, math.ceil((exp_ms - now_ms) / 1000) + 60)
redis.call('ZADD', active_key, now_ms + tonumber(ARGV[5]), ARGV[3])
redis.call('EXPIRE', active_key, key_ttl)
return 1
"""

# ARGV[1] = key_prefix, ARGV[2] = attempt_id, ARGV[3] = token
_RELEASE_LUA = """
local prefix = ARGV[1] .. ':' .. ARGV[2]
redis.call('ZREM', prefix .. ':active', ARGV[3])
redis.call('ZREM', prefix .. ':waiting', ARGV[3])
redis.call('ZREM', prefix .. ':exp', ARGV[3])
return 1
"""


def _utc_now(value: datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("시간대(timezone)가 포함된 datetime이 필요합니다.")
    return value.astimezone(timezone.utc)


async def enable_r2_toggle(
    redis: Redis,
    *,
    attempt_id: str,
    incident_id: str,
    max_concurrency: int = DEFAULT_R2_MAX_CONCURRENCY,
    queue_max: int = DEFAULT_R2_QUEUE_MAX,
    queue_timeout_s: float = DEFAULT_QUEUE_TIMEOUT_S,
    max_minutes: int = DEFAULT_MAX_MINUTES,
    policy_version: str = POLICY_VERSION,
    now: datetime | None = None,
    expires_at: datetime | None = None,
    active_key: str = ACTIVE_ACTION_KEY,
) -> R2ApplyReceipt:
    """`policy:route:active`에 R2 조치를 원자적으로 활성화한다.

    - 실제 조치 집행 상한은 `expires_at`(= `enabled_at + max_minutes`)으로 정확히 고정된다.
    - Redis 물리 키 수명은 `POLICY_ACTIVE_TTL = 남은 초 + 60초`로 설정해 만료 직후 감사·정리를 지원한다.
    - 같은 `attempt_id`가 이미 활성 상태면 중복 재적용하지 않고 기존 상태를 그대로 돌려준다.
    - 다른 `attempt_id`가 아직 만료되지 않은 상태로 켜져 있으면 `R2ToggleConflictError`로 차단한다.
    """
    if not attempt_id or not incident_id:
        raise ValueError("attempt_id와 incident_id는 필수입니다.")
    if type(max_concurrency) is not int or max_concurrency < 1:
        raise ValueError("max_concurrency는 1 이상의 정수여야 합니다.")
    if type(queue_max) is not int or queue_max < 0:
        raise ValueError("queue_max는 0 이상의 정수여야 합니다.")
    if not math.isfinite(queue_timeout_s) or queue_timeout_s <= 0:
        raise ValueError("queue_timeout_s는 양수여야 합니다.")
    if type(max_minutes) is not int or max_minutes < 1:
        raise ValueError("max_minutes는 1 이상의 정수여야 합니다.")

    current = _utc_now(now)
    policy_cap = current + timedelta(minutes=max_minutes)
    target_expires = _utc_now(expires_at) if expires_at is not None else policy_cap
    if target_expires <= current:
        raise ValueError("expires_at은 현재 시각보다 뒤여야 합니다.")
    if target_expires > policy_cap:
        raise ValueError("expires_at이 정책 최대 적용 시간(max_minutes)을 초과합니다.")

    candidate = R2ToggleState(
        action="bounded_queue_adjust",
        attempt_id=attempt_id,
        incident_id=incident_id,
        policy_version=policy_version,
        max_concurrency=max_concurrency,
        queue_max=queue_max,
        queue_timeout_s=float(queue_timeout_s),
        enabled_at=current,
        expires_at=target_expires,
    )
    remaining_s = max(1, math.ceil((target_expires - current).total_seconds()))
    safety_ttl_s = remaining_s + POLICY_ACTIVE_SAFETY_MARGIN_S
    now_ms = int(round(current.timestamp() * 1000))
    payload_json = json.dumps(candidate.to_payload(), ensure_ascii=False, separators=(",", ":"))

    outcome = await redis.eval(_ENABLE_LUA, 1, active_key, attempt_id, now_ms, payload_json, safety_ttl_s)
    tag = outcome[0] if isinstance(outcome, list) and outcome else ""
    detail = outcome[1] if isinstance(outcome, list) and len(outcome) > 1 else ""
    if tag == "SAME":
        existing = R2ToggleState.from_payload(json.loads(detail))
        return R2ApplyReceipt(state=existing, applied=False, already_active=True)
    if tag == "CONFLICT":
        raise R2ToggleConflictError(detail or None)
    return R2ApplyReceipt(state=candidate, applied=True, already_active=False)


async def disable_r2_toggle(
    redis: Redis,
    *,
    attempt_id: str | None = None,
    active_key: str = ACTIVE_ACTION_KEY,
    key_prefix: str = R2_KEY_PREFIX,
) -> R2DisableReceipt:
    """활성(또는 `+60s` 안전 유예 구간 내) R2 토글을 원자적으로 해제하고 임대 키를 정리한다."""
    expected = attempt_id or ""
    outcome = await redis.eval(_DISABLE_LUA, 1, active_key, expected, key_prefix)
    tag = outcome[0] if isinstance(outcome, list) and outcome else ""
    current_attempt = (outcome[1] or None) if isinstance(outcome, list) and len(outcome) > 1 else None
    if tag == "DISABLED":
        return R2DisableReceipt(disabled=True, reason="disabled", active_attempt_id=current_attempt)
    if tag == "MISMATCH":
        return R2DisableReceipt(disabled=False, reason="attempt_mismatch", active_attempt_id=current_attempt)
    return R2DisableReceipt(disabled=False, reason="already_inactive", active_attempt_id=None)


async def get_r2_toggle_record(
    redis: Redis,
    *,
    now: datetime | None = None,
    active_key: str = ACTIVE_ACTION_KEY,
) -> R2ToggleRecord | None:
    """`policy:route:active` 레코드를 조회하고 정책 만료 여부(`expired`)를 함께 반환한다."""
    raw = await redis.get(active_key)
    if not raw:
        return None
    try:
        state = R2ToggleState.from_payload(json.loads(raw))
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
    ttl_val = await redis.ttl(active_key)
    current = _utc_now(now)
    return R2ToggleRecord(
        state=state,
        expired=current >= state.expires_at,
        redis_ttl_s=int(ttl_val) if isinstance(ttl_val, int) and ttl_val >= 0 else None,
    )


async def get_active_r2_toggle(
    redis: Redis,
    *,
    now: datetime | None = None,
    active_key: str = ACTIVE_ACTION_KEY,
) -> R2ToggleState | None:
    """현재 정책상 유효(`now < expires_at`)한 R2 토글만 반환한다. 만료됐거나 없으면 None."""
    record = await get_r2_toggle_record(redis, now=now, active_key=active_key)
    if record is None or record.expired:
        return None
    return record.state


async def reconcile_r2_with_db_state(
    redis: Redis,
    *,
    db_active_attempt: Mapping[str, Any] | None = None,
    claimed_reservation: Mapping[str, Any] | None = None,
    max_concurrency: int = DEFAULT_R2_MAX_CONCURRENCY,
    queue_max: int = DEFAULT_R2_QUEUE_MAX,
    queue_timeout_s: float = DEFAULT_QUEUE_TIMEOUT_S,
    now: datetime | None = None,
    active_key: str = ACTIVE_ACTION_KEY,
    key_prefix: str = R2_KEY_PREFIX,
) -> R2ReconcileResult:
    """Worker 재시작·DB 기록 실패·Redis 재시작 시 Redis↔DB R2 토글 정합성을 복구한다."""
    current = _utc_now(now)
    record = await get_r2_toggle_record(redis, now=current, active_key=active_key)
    redis_state = record.state if record is not None and not record.expired else None

    if db_active_attempt is not None and db_active_attempt.get("action") == "bounded_queue_adjust":
        attempt_id = str(db_active_attempt["attempt_id"])
        incident_id = str(db_active_attempt["incident_id"])
        disabled_at = db_active_attempt.get("action_disabled_at")
        enabled_at = db_active_attempt.get("action_enabled_at")
        raw_expires = db_active_attempt.get("expires_at")
        stop = db_active_attempt.get("stop_condition")
        max_minutes = (
            int(stop["max_minutes"])
            if isinstance(stop, Mapping) and type(stop.get("max_minutes")) is int
            else DEFAULT_MAX_MINUTES
        )
        if isinstance(enabled_at, str):
            enabled_at = datetime.fromisoformat(enabled_at)
        if isinstance(raw_expires, str):
            raw_expires = datetime.fromisoformat(raw_expires)
        enabled_utc = _utc_now(enabled_at) if isinstance(enabled_at, datetime) else current
        expires_utc = (
            _utc_now(raw_expires)
            if isinstance(raw_expires, datetime)
            else enabled_utc + timedelta(minutes=max_minutes)
        )

        if disabled_at is None and current < expires_utc:
            if redis_state is not None and redis_state.attempt_id == attempt_id:
                return R2ReconcileResult(outcome="in_sync", attempt_id=attempt_id, state=redis_state)
            if record is not None and record.state.attempt_id != attempt_id:
                await disable_r2_toggle(
                    redis,
                    attempt_id=record.state.attempt_id,
                    active_key=active_key,
                    key_prefix=key_prefix,
                )
            receipt = await enable_r2_toggle(
                redis,
                attempt_id=attempt_id,
                incident_id=incident_id,
                max_concurrency=max_concurrency,
                queue_max=queue_max,
                queue_timeout_s=queue_timeout_s,
                max_minutes=max_minutes,
                policy_version=str(db_active_attempt.get("policy_version") or POLICY_VERSION),
                now=current,
                expires_at=expires_utc,
                active_key=active_key,
            )
            return R2ReconcileResult(
                outcome="restored_missing_toggle",
                attempt_id=attempt_id,
                state=receipt.state,
            )

    # Case A: 토글 적용 직후 Worker 종료(DB는 claimed 상태, recovery_attempts 행 미기록)
    # 정책 유예(+60s) 안에 만료된 레코드라도 동일 attempt_id가 확인되면 채택 후 상위 실행기가 적용·만료 원복을 순서대로 기록하게 할 수 있다.
    if (
        claimed_reservation is not None
        and claimed_reservation.get("status") == "claimed"
        and claimed_reservation.get("action") == "bounded_queue_adjust"
        and record is not None
        and record.state.attempt_id == claimed_reservation.get("attempt_id")
    ):
        # Preserve the record until execute_reservation() stores the original
        # enabled_at and performs the expired-toggle rollback. Removing it here
        # would make a claimed reservation look unapplied and reset its clock.
        return R2ReconcileResult(
            outcome="adopted_existing_toggle",
            attempt_id=record.state.attempt_id,
            state=record.state,
        )

    if record is not None:
        await disable_r2_toggle(
            redis,
            attempt_id=record.state.attempt_id,
            active_key=active_key,
            key_prefix=key_prefix,
        )
        return R2ReconcileResult(outcome="disabled_orphan_toggle", attempt_id=record.state.attempt_id, state=None)

    return R2ReconcileResult(outcome="noop_inactive", attempt_id=None, state=None)


class _LocalFallbackLimiter:
    """R2 활성 중 Redis 연결이 끊겼을 때 `expires_at`까지 프로세스 로컬 동시성·대기열 상한을 유지한다."""

    def __init__(self, state: R2ToggleState) -> None:
        self.attempt_id = state.attempt_id
        self.max_concurrency = state.max_concurrency
        self.queue_max = state.queue_max
        self.queue_timeout_s = state.queue_timeout_s
        self.expires_at_ms = state.expires_at_ms
        self._semaphore = asyncio.Semaphore(state.max_concurrency)
        self._waiting = 0

    @asynccontextmanager
    async def guard(self, *, request_deadline: float | None, emit_queue: Callable[[int], None]) -> AsyncIterator[bool]:
        if self._semaphore.locked():
            if self._waiting >= self.queue_max:
                emit_queue(self._waiting)
                observation = route_metrics.current_observation()
                if observation is not None:
                    observation.emit(
                        "result",
                        status="rejected",
                        reason="r2_queue_full",
                        valid=False,
                        ms=observation.elapsed_ms(),
                    )
                raise ApiError(503, ROUTE_OVERLOADED_CODE, ROUTE_OVERLOADED_MESSAGE, True, retry_after=1)
            self._waiting += 1
            emit_queue(self._waiting)
            loop = asyncio.get_running_loop()
            timeout = self.queue_timeout_s
            if request_deadline is not None:
                timeout = min(timeout, max(0.001, request_deadline - loop.time()))
            try:
                await asyncio.wait_for(self._semaphore.acquire(), timeout=timeout)
            except TimeoutError:
                observation = route_metrics.current_observation()
                if observation is not None:
                    observation.emit(
                        "result",
                        status="rejected",
                        reason="r2_queue_timeout",
                        valid=False,
                        ms=observation.elapsed_ms(),
                    )
                raise R2QueueTimeoutError(ROUTE_QUEUE_TIMEOUT_MESSAGE) from None
            finally:
                self._waiting -= 1
        else:
            emit_queue(self._waiting)
            await self._semaphore.acquire()

        try:
            yield True
        finally:
            self._semaphore.release()


class R2DistributedGate:
    """다중 API 프로세스가 Redis를 통해 공유하는 R2 동시 실행·대기열 게이트."""

    def __init__(
        self,
        redis: Redis | None = None,
        *,
        redis_url: str | None = None,
        active_key: str = ACTIVE_ACTION_KEY,
        key_prefix: str = R2_KEY_PREFIX,
        lease_ttl_ms: int = DEFAULT_LEASE_TTL_MS,
        lease_heartbeat_s: float | None = None,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        wall_clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self._injected_redis = redis
        self._redis_url = redis_url
        self._owned_redis: Redis | None = None
        self._owned_loop: asyncio.AbstractEventLoop | None = None
        self.active_key = active_key
        self.key_prefix = key_prefix
        self.lease_ttl_ms = max(300, int(lease_ttl_ms))
        default_hb = max(0.1, (self.lease_ttl_ms / 1000.0) / 3.0)
        self.lease_heartbeat_s = max(0.05, float(lease_heartbeat_s)) if lease_heartbeat_s is not None else default_hb
        self.poll_interval_s = max(0.005, float(poll_interval_s))
        self._wall_clock_ms = wall_clock_ms or (lambda: int(round(time() * 1000)))
        self._cached_active_state: R2ToggleState | None = None
        self._local_fallback: _LocalFallbackLimiter | None = None
        self.redis_fail_open_count = 0
        self.redis_local_fallback_count = 0
        self.lease_renewal_count = 0

    def _client(self) -> Redis | None:
        if self._injected_redis is not None:
            return self._injected_redis
        url = self._redis_url if self._redis_url is not None else os.getenv("REDIS_URL", "").strip()
        if not url:
            return None
        loop = asyncio.get_running_loop()
        if self._owned_redis is None or self._owned_loop is not loop:
            self._owned_redis = Redis.from_url(
                url,
                decode_responses=True,
                socket_timeout=0.5,
                socket_connect_timeout=0.5,
            )
            self._owned_loop = loop
        return self._owned_redis

    async def aclose(self) -> None:
        if self._owned_redis is not None:
            with suppress(Exception):
                await self._owned_redis.aclose()
            self._owned_redis = None
            self._owned_loop = None

    def remember_active_toggle(self, state: R2ToggleState | None) -> None:
        """활성 R2 상태를 캐시해 Redis 장애 시에도 `expires_at`까지 로컬 보호를 이어갈 수 있게 한다."""
        if state is None:
            self._cached_active_state = None
            self._local_fallback = None
            return
        self._cached_active_state = state
        if (
            self._local_fallback is None
            or self._local_fallback.attempt_id != state.attempt_id
            or self._local_fallback.max_concurrency != state.max_concurrency
            or self._local_fallback.queue_max != state.queue_max
            or self._local_fallback.expires_at_ms != state.expires_at_ms
        ):
            self._local_fallback = _LocalFallbackLimiter(state)

    def _remember_raw_json(self, raw_json: object) -> None:
        if not isinstance(raw_json, str) or not raw_json:
            return
        try:
            state = R2ToggleState.from_payload(json.loads(raw_json))
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        self.remember_active_toggle(state)

    def _active_local_fallback(self) -> _LocalFallbackLimiter | None:
        state = self._cached_active_state
        if state is None:
            return None
        if self._wall_clock_ms() >= state.expires_at_ms:
            self.remember_active_toggle(None)
            return None
        if self._local_fallback is None:
            self._local_fallback = _LocalFallbackLimiter(state)
        return self._local_fallback

    @staticmethod
    def _emit_queue_depth(depth: int) -> None:
        observation = route_metrics.current_observation()
        if observation is not None and depth >= 0:
            observation.emit("queue", depth=int(depth))

    async def _lease_heartbeat_loop(
        self,
        client: Redis,
        attempt_id: str,
        token: str,
        stop_event: asyncio.Event,
    ) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.lease_heartbeat_s)
                return
            except TimeoutError:
                pass
            try:
                renewed = await client.eval(
                    _RENEW_LEASE_LUA,
                    1,
                    self.active_key,
                    self.key_prefix,
                    attempt_id,
                    token,
                    self._wall_clock_ms(),
                    self.lease_ttl_ms,
                )
                if renewed == 1:
                    self.lease_renewal_count += 1
                else:
                    return
            except RedisError:
                # 일시적 Redis 오류 시 다음 하트비트에서 재시도한다.
                continue

    @asynccontextmanager
    async def guard_return_route(self, *, request_deadline: float | None = None) -> AsyncIterator[bool]:
        """귀가 경로(`direction == "return"`) 요청 진입 시 R2 동시성·대기열을 제어한다."""
        client = self._client()
        if client is None:
            yield False
            return

        token = f"{os.getpid()}:{uuid4().hex}"
        now_ms = self._wall_clock_ms()
        wait_lease_ms = max(2000, int(self.poll_interval_s * 1000) * 20)
        acquired_attempt: str | None = None
        enqueued_attempt: str | None = None

        try:
            outcome = await client.eval(
                _ACQUIRE_OR_ENQUEUE_LUA,
                1,
                self.active_key,
                self.key_prefix,
                token,
                now_ms,
                self.lease_ttl_ms,
                wait_lease_ms,
            )
        except RedisError:
            fallback = self._active_local_fallback()
            if fallback is not None:
                self.redis_local_fallback_count += 1
                logger.warning("W50 R2 Redis unavailable while R2 active; enforcing process-local fallback gate")
                async with fallback.guard(request_deadline=request_deadline, emit_queue=self._emit_queue_depth):
                    yield True
                return
            self.redis_fail_open_count += 1
            logger.warning("W50 R2 gate unavailable with no active toggle; falling back to baseline route execution")
            yield False
            return

        tag = outcome[0] if isinstance(outcome, list) and outcome else "BYPASS"
        depth = int(outcome[1]) if isinstance(outcome, list) and len(outcome) > 1 else 0
        attempt_id = str(outcome[2]) if isinstance(outcome, list) and len(outcome) > 2 else ""
        timeout_ms = int(outcome[3]) if isinstance(outcome, list) and len(outcome) > 3 else int(DEFAULT_QUEUE_TIMEOUT_S * 1000)
        raw_cfg = outcome[4] if isinstance(outcome, list) and len(outcome) > 4 else ""

        if tag == "BYPASS":
            self.remember_active_toggle(None)
            yield False
            return

        self._remember_raw_json(raw_cfg)
        self._emit_queue_depth(depth)

        if tag == "OVERLOADED":
            observation = route_metrics.current_observation()
            if observation is not None:
                observation.emit(
                    "result",
                    status="rejected",
                    reason="r2_queue_full",
                    valid=False,
                    ms=observation.elapsed_ms(),
                )
            raise ApiError(503, ROUTE_OVERLOADED_CODE, ROUTE_OVERLOADED_MESSAGE, True, retry_after=1)

        if tag == "ACQUIRED":
            acquired_attempt = attempt_id
        elif tag == "QUEUED":
            enqueued_attempt = attempt_id
            wait_budget_s = max(0.01, timeout_ms / 1000.0)
            loop = asyncio.get_running_loop()
            wait_deadline = loop.time() + wait_budget_s
            if request_deadline is not None:
                wait_deadline = min(wait_deadline, request_deadline)
            try:
                while True:
                    remaining = wait_deadline - loop.time()
                    if remaining <= 0:
                        observation = route_metrics.current_observation()
                        if observation is not None:
                            observation.emit(
                                "result",
                                status="rejected",
                                reason="r2_queue_timeout",
                                valid=False,
                                ms=observation.elapsed_ms(),
                            )
                        raise R2QueueTimeoutError(ROUTE_QUEUE_TIMEOUT_MESSAGE)
                    await asyncio.sleep(min(self.poll_interval_s, remaining))
                    try:
                        polled = await client.eval(
                            _POLL_PROMOTE_LUA,
                            1,
                            self.active_key,
                            self.key_prefix,
                            attempt_id,
                            token,
                            self._wall_clock_ms(),
                            self.lease_ttl_ms,
                            wait_lease_ms,
                        )
                    except RedisError:
                        enqueued_attempt = None
                        fallback = self._active_local_fallback()
                        if fallback is not None:
                            self.redis_local_fallback_count += 1
                            logger.warning("W50 R2 queue poll lost Redis; switching waiter to process-local fallback gate")
                            async with fallback.guard(request_deadline=wait_deadline, emit_queue=self._emit_queue_depth):
                                yield True
                            return
                        self.redis_fail_open_count += 1
                        logger.warning("W50 R2 queue poll failed with no cached toggle; releasing to baseline execution")
                        yield False
                        return

                    poll_tag = polled[0] if isinstance(polled, list) and polled else "BYPASS"
                    poll_depth = int(polled[1]) if isinstance(polled, list) and len(polled) > 1 else 0
                    poll_raw = polled[2] if isinstance(polled, list) and len(polled) > 2 else ""
                    if poll_raw:
                        self._remember_raw_json(poll_raw)
                    self._emit_queue_depth(poll_depth)
                    if poll_tag == "BYPASS":
                        self.remember_active_toggle(None)
                        enqueued_attempt = None
                        yield False
                        return
                    if poll_tag == "ACQUIRED":
                        enqueued_attempt = None
                        acquired_attempt = attempt_id
                        break
            except BaseException:
                if enqueued_attempt:
                    with suppress(RedisError):
                        await client.eval(_RELEASE_LUA, 0, self.key_prefix, enqueued_attempt, token)
                    enqueued_attempt = None
                raise

        heartbeat_stop = asyncio.Event()
        heartbeat_task: asyncio.Task[None] | None = None
        if acquired_attempt:
            heartbeat_task = asyncio.create_task(
                self._lease_heartbeat_loop(client, acquired_attempt, token, heartbeat_stop)
            )
        try:
            yield True
        finally:
            heartbeat_stop.set()
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat_task
            target_attempt = acquired_attempt or enqueued_attempt
            if target_attempt:
                with suppress(RedisError):
                    await client.eval(_RELEASE_LUA, 0, self.key_prefix, target_attempt, token)
