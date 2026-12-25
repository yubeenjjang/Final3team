"""Isolated F-1 (DEMO_F1) DB latency trial runtime and safeguards.

Reuses the existing admin trial API, public DB incident/action tables, and
production healing-worker without touching global R2 Redis keys or affecting
real user traffic.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Mapping
from time import perf_counter
from typing import Any
from uuid import uuid4

from api.healing.latency_trial import DB_LIMIT_MS, USER_LIMIT_MS
from api.healing.r2_runtime import R2_KEY_PREFIX

F1_TRIAL_SCENARIO = "DEMO_F1"
F1_TRIAL_CODE_VERSION = "aws-f1-db-latency-trial"
F1_TRIAL_ACTION = "valid_cache_serve"
F1_TRIAL_LOCK_KEY = "noldaga:healing:trial_f1:lock"
F1_TRIAL_CACHE_PREFIX = "noldaga:healing:trial_f1:cache:"
F1_TRIAL_MAX_TTL_S = 240

_RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def f1_trial_enabled() -> bool:
    """Return True only when HEALING_TRIAL_F1_ENABLED is explicitly 'true'."""
    return os.getenv("HEALING_TRIAL_F1_ENABLED", "").strip().lower() == "true"


def f1_cache_key(incident_id: str) -> str:
    key = f"{F1_TRIAL_CACHE_PREFIX}{incident_id}"
    if key.startswith(R2_KEY_PREFIX):
        raise ValueError("F-1 trial cache key must never overlap global R2_KEY_PREFIX")
    return key


def is_f1_trial_incident(
    incident: Mapping[str, Any] | None,
    simulation: Mapping[str, Any] | None,
) -> bool:
    """Verify that an incident is a genuine F-1 isolated trial with real detection metrics.

    Rejects raw/synthetic incident INSERTs that lack verified two-window latency metrics.
    """
    if not isinstance(incident, Mapping) or not isinstance(simulation, Mapping):
        return False
    if incident.get("injected_test") is not True:
        return False
    if simulation.get("code_version") != F1_TRIAL_CODE_VERSION:
        return False
    before = incident.get("before_metrics")
    if not isinstance(before, Mapping):
        return False
    baseline = before.get("metrics_baseline")
    detection = before.get("detection")
    metrics_before = before.get("metrics_before")
    if not isinstance(baseline, Mapping):
        return False
    if baseline.get("festival_demo") != F1_TRIAL_SCENARIO:
        return False
    src = metrics_before if isinstance(metrics_before, Mapping) and "db_p95_ms" in metrics_before else detection
    if not isinstance(src, Mapping):
        return False
    user_p95 = src.get("user_p95_ms")
    db_p95 = src.get("db_p95_ms")
    observed_windows = src.get("observed_windows")
    if not (isinstance(user_p95, (int, float)) and not isinstance(user_p95, bool)):
        return False
    if not (isinstance(db_p95, (int, float)) and not isinstance(db_p95, bool)):
        return False
    if not (isinstance(observed_windows, int) and not isinstance(observed_windows, bool)):
        return False
    return (
        observed_windows >= 2
        and float(user_p95) > USER_LIMIT_MS
        and float(db_p95) > DB_LIMIT_MS
    )


async def acquire_f1_lock(redis: Any, *, ttl_s: int = 180) -> str | None:
    """Acquire a distributed single-run lock in Redis. Returns owner token or None."""
    token = str(uuid4())
    bounded_ttl = max(30, min(int(ttl_s), F1_TRIAL_MAX_TTL_S))
    acquired = await redis.set(F1_TRIAL_LOCK_KEY, token, nx=True, ex=bounded_ttl)
    return token if acquired else None


async def release_f1_lock(redis: Any, token: str | None) -> bool:
    """Release the distributed lock only if owned by ``token``."""
    if not token:
        return False
    try:
        removed = await redis.eval(_RELEASE_LOCK_LUA, 1, F1_TRIAL_LOCK_KEY, token)
        return bool(removed)
    except Exception:
        # Fallback for minimal fake Redis implementations in unit tests.
        current = await redis.get(F1_TRIAL_LOCK_KEY)
        if isinstance(current, bytes):
            current = current.decode("utf-8", errors="ignore")
        if current == token:
            await redis.delete(F1_TRIAL_LOCK_KEY)
            return True
        return False


async def activate_f1_trial_cache(
    redis: Any,
    incident_id: str,
    *,
    ttl_s: int = 180,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Enable trial-only cache flag in Redis with bounded TTL (never touches global R2)."""
    key = f1_cache_key(incident_id)
    bounded_ttl = max(15, min(int(ttl_s), F1_TRIAL_MAX_TTL_S))
    body = {
        "incident_id": incident_id,
        "action": F1_TRIAL_ACTION,
        "scope": "trial_f1_only",
        "ttl_s": bounded_ttl,
        **(dict(payload) if payload else {}),
    }
    await redis.set(key, json.dumps(body, ensure_ascii=False), ex=bounded_ttl)
    return {"key": key, "ttl_s": bounded_ttl, "action": F1_TRIAL_ACTION}


async def is_f1_trial_cache_active(redis: Any, incident_id: str) -> bool:
    key = f1_cache_key(incident_id)
    raw = await redis.get(key)
    return raw is not None


async def deactivate_f1_trial_cache(redis: Any, incident_id: str) -> bool:
    key = f1_cache_key(incident_id)
    removed = await redis.delete(key)
    return bool(removed)


async def probe_isolated_member_db(
    *,
    injected_delay_s: float = 0.0,
    db_query: Any | None = None,
) -> tuple[tuple[str, ...], float]:
    """Run a single read-only SELECT and apply request-local artificial delay.

    Never executes pg_sleep, DDL, or writes; general user traffic is unaffected.
    """
    start = perf_counter()
    if db_query is not None:
        outcome = await db_query()
    else:
        from sqlalchemy import text
        from shared.db.session import service_db_session

        def _read_member() -> tuple[str, ...]:
            with service_db_session() as db:
                # Read-only single-row member table probe (zero writes, zero locks).
                db.execute(text("SELECT user_id FROM public.users LIMIT 1"))
            return ("family_relaxed",)

        outcome = await asyncio.to_thread(_read_member)
    if injected_delay_s > 0:
        await asyncio.sleep(injected_delay_s)
    elapsed_ms = (perf_counter() - start) * 1000.0
    return outcome, elapsed_ms
