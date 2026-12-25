"""Offline verification for F-1 (DEMO_F1) AWS worker integration and safeguards."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest

from api.healing.f1_trial_runtime import (
    F1_TRIAL_ACTION,
    F1_TRIAL_CACHE_PREFIX,
    F1_TRIAL_CODE_VERSION,
    F1_TRIAL_SCENARIO,
    acquire_f1_lock,
    activate_f1_trial_cache,
    deactivate_f1_trial_cache,
    f1_cache_key,
    is_f1_trial_cache_active,
    is_f1_trial_incident,
    probe_isolated_member_db,
    release_f1_lock,
)
from api.healing.policy import W48RecoveryPolicy
from api.healing.r2_runtime import R2_KEY_PREFIX
from api.jobs.healing_worker import AutoHealingWorker
from api.routers.admin import operations


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.store:
            return False
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def delete(self, key: str) -> int:
        existed = key in self.store
        self.store.pop(key, None)
        self.ttls.pop(key, None)
        return 1 if existed else 0


def _verified_f1_incident() -> tuple[dict[str, Any], dict[str, Any]]:
    incident = {
        "incident_id": "inc-f1-001",
        "failure_domain": "internal_route",
        "injected_test": True,
        "before_metrics": {
            "metrics_baseline": {"festival_demo": F1_TRIAL_SCENARIO, "p95_ms": 80.0},
            "detection": {"user_p95_ms": 580.0, "db_p95_ms": 545.0, "observed_windows": 2},
        },
    }
    simulation = {"code_version": F1_TRIAL_CODE_VERSION}
    return incident, simulation


def test_prod_allows_only_demo_f1_when_flag_enabled(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HEALING_LAB_ENABLED", "false")
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("HEALING_TRIAL_F1_ENABLED", "false")
    assert operations._allowed_trial_scenarios() == []

    monkeypatch.setenv("HEALING_TRIAL_F1_ENABLED", "true")
    allowed = operations._allowed_trial_scenarios()
    assert allowed == [F1_TRIAL_SCENARIO]
    for blocked in ("A1", "A2", "DEMO_A1", "DEMO_B1", "DEMO_C1", "DEMO_D1"):
        assert blocked not in allowed


def test_real_detection_distinguished_from_raw_incident_insert():
    incident, simulation = _verified_f1_incident()
    assert is_f1_trial_incident(incident, simulation) is True

    # Raw INSERT without 2-window latency detection must be rejected.
    raw_insert = {
        "incident_id": "inc-fake",
        "failure_domain": "internal_route",
        "injected_test": True,
        "before_metrics": {"metrics_baseline": {"festival_demo": F1_TRIAL_SCENARIO}},
    }
    assert is_f1_trial_incident(raw_insert, simulation) is False

    # Below threshold or single window must be rejected.
    weak = {
        **incident,
        "before_metrics": {
            "metrics_baseline": {"festival_demo": F1_TRIAL_SCENARIO},
            "detection": {"user_p95_ms": 580.0, "db_p95_ms": 120.0, "observed_windows": 2},
        },
    }
    assert is_f1_trial_incident(weak, simulation) is False


def test_policy_blocks_all_global_actions_and_allows_only_valid_cache_serve(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HEALING_TRIAL_F1_ENABLED", "true")
    incident, simulation = _verified_f1_incident()
    policy = W48RecoveryPolicy()
    result = policy.evaluate(
        incident=incident,
        simulation=simulation,
        active=[],
        attempts_used=0,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert [item.action for item in result.allowed] == [F1_TRIAL_ACTION]
    denied_names = {item.action for item in result.not_allowed}
    for global_action in (
        "bounded_queue_adjust",
        "singleflight_enable",
        "safe_degrade",
        "fallback_provider_switch",
    ):
        assert global_action in denied_names


def test_worker_executor_blocks_global_r2_and_uses_trial_only_redis_key(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HEALING_TRIAL_F1_ENABLED", "true")
    fake_redis = _FakeRedis()
    worker = AutoHealingWorker(
        worker_id="test-f1-worker",
        redis=fake_redis,  # type: ignore[arg-type]
        diagnosis_judge=lambda _: {},
        recovery_judge=lambda _: {},
    )
    incident, simulation = _verified_f1_incident()

    async def run():
        with pytest.raises(RuntimeError, match="blocks global recovery action"):
            await worker.execute_f1_trial_action(incident, simulation, "bounded_queue_adjust")

        receipt = await worker.execute_f1_trial_action(incident, simulation, F1_TRIAL_ACTION, ttl_s=120)
        assert receipt["key"].startswith(F1_TRIAL_CACHE_PREFIX)
        assert not receipt["key"].startswith(R2_KEY_PREFIX)
        assert fake_redis.ttls[receipt["key"]] == 120
        assert await is_f1_trial_cache_active(fake_redis, "inc-f1-001") is True
        assert not any(k.startswith(R2_KEY_PREFIX) for k in fake_redis.store)

        # Cleanup / rollback removes trial cache key.
        assert await worker.cleanup_f1_trial_action("inc-f1-001") is True
        assert await is_f1_trial_cache_active(fake_redis, "inc-f1-001") is False

    asyncio.run(run())


def test_distributed_lock_prevents_duplicates_and_protects_ownership():
    fake_redis = _FakeRedis()

    async def run():
        tok1 = await acquire_f1_lock(fake_redis, ttl_s=90)
        assert tok1 is not None
        assert await acquire_f1_lock(fake_redis, ttl_s=90) is None
        # Wrong token cannot release another owner's lock.
        assert await release_f1_lock(fake_redis, "wrong-token") is False
        assert await release_f1_lock(fake_redis, tok1) is True
        # Can re-acquire after clean release.
        tok2 = await acquire_f1_lock(fake_redis, ttl_s=90)
        assert tok2 is not None
        assert await release_f1_lock(fake_redis, tok2) is True

    asyncio.run(run())


def test_isolated_member_db_probe_applies_request_local_delay():
    async def fake_select():
        return ("family_relaxed",)

    async def run():
        outcome, fast_ms = await probe_isolated_member_db(injected_delay_s=0.0, db_query=fake_select)
        assert outcome == ("family_relaxed",)
        assert fast_ms < 50.0
        outcome2, slow_ms = await probe_isolated_member_db(injected_delay_s=0.04, db_query=fake_select)
        assert outcome2 == ("family_relaxed",)
        assert slow_ms >= 35.0

    asyncio.run(run())


def test_f1_cache_key_never_overlaps_r2_prefix():
    key = f1_cache_key("inc-123")
    assert key.startswith(F1_TRIAL_CACHE_PREFIX)
    assert not key.startswith(R2_KEY_PREFIX)


def test_end_to_end_f1_trial_with_real_worker_process_pending_reservations(monkeypatch):
    """End-to-end: _run_aws_f1_worker_trial + AutoHealingWorker.process_pending_reservations."""
    import threading
    from api.healing.local_recovery_trial import LocalRecoveryTrial

    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HEALING_TRIAL_F1_ENABLED", "true")
    fake_redis = _FakeRedis()
    recorded: dict[str, Any] = {}
    claimed_attempts: list[str] = []

    class _FakeService:
        def list_pending_reservations(self, *, statuses=(), limit=50):
            if not recorded:
                return []
            return [
                {
                    "attempt_id": "att-f1-e2e",
                    "incident_id": recorded["incident_id"],
                    "action": F1_TRIAL_ACTION,
                },
                {
                    # Even if a global R2 reservation existed for F-1, worker must skip it.
                    "attempt_id": "att-f1-r2-blocked",
                    "incident_id": recorded["incident_id"],
                    "action": "bounded_queue_adjust",
                },
            ]

        def get_incident(self, incident_id: str):
            if recorded.get("incident_id") != incident_id:
                return None
            return {
                "incident_id": incident_id,
                "failure_domain": recorded["failure_domain"],
                "injected_test": recorded["injected_test"],
                "before_metrics": {
                    "metrics_baseline": recorded["metrics_baseline"],
                    "detection": recorded["detection"],
                },
                "simulation": {"code_version": recorded["code_version"]},
            }

        def claim_reservation(self, attempt_id: str):
            claimed_attempts.append(attempt_id)
            return {"attempt_id": attempt_id, "status": "claimed"}

    worker = AutoHealingWorker(
        worker_id="test-f1-e2e-worker",
        redis=fake_redis,  # type: ignore[arg-type]
        service=_FakeService(),  # type: ignore[arg-type]
        diagnosis_judge=lambda _: {},
        recovery_judge=lambda _: {},
    )

    def fake_record_detection(**kwargs):
        recorded.update(kwargs)
        recorded["incident_id"] = "inc-f1-e2e-001"
        # Trigger real AutoHealingWorker reservation processing on a background thread.
        threading.Thread(
            target=lambda: asyncio.run(worker.process_pending_reservations()),
            daemon=True,
        ).start()
        return recorded["incident_id"]

    async def fake_select():
        return ("family_relaxed",)

    trial = LocalRecoveryTrial(scenario=F1_TRIAL_SCENARIO, duration_s=90, judge_mode="rules")
    trial._run_aws_f1_worker_trial(
        acquire_f1_lock=acquire_f1_lock,
        release_f1_lock=release_f1_lock,
        is_f1_trial_cache_active=is_f1_trial_cache_active,
        deactivate_f1_trial_cache=deactivate_f1_trial_cache,
        probe_isolated_member_db=probe_isolated_member_db,
        code_version=F1_TRIAL_CODE_VERSION,
        redis_client=fake_redis,
        db_query=fake_select,
        window_s=0.0,
        worker_wait_s=5.0,
        poll_interval_s=0.05,
        record_detection_fn=fake_record_detection,
    )

    snap = trial.snapshot()
    assert snap["incident_id"] == "inc-f1-e2e-001"
    assert claimed_attempts == ["att-f1-e2e"]
    # Global R2 key must never be touched; trial cache and distributed lock must be cleaned up.
    assert not any(k.startswith(R2_KEY_PREFIX) for k in fake_redis.store)
    assert fake_redis.store == {}


def test_end_to_end_f1_trial_cleans_up_lock_and_cache_on_worker_timeout(monkeypatch):
    from api.healing.local_recovery_trial import LocalRecoveryTrial

    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HEALING_TRIAL_F1_ENABLED", "true")
    fake_redis = _FakeRedis()

    async def fake_select():
        return ("family_relaxed",)

    trial = LocalRecoveryTrial(scenario=F1_TRIAL_SCENARIO, duration_s=90, judge_mode="rules")
    with pytest.raises(RuntimeError, match="did not activate F-1 trial cache"):
        trial._run_aws_f1_worker_trial(
            acquire_f1_lock=acquire_f1_lock,
            release_f1_lock=release_f1_lock,
            is_f1_trial_cache_active=is_f1_trial_cache_active,
            deactivate_f1_trial_cache=deactivate_f1_trial_cache,
            probe_isolated_member_db=probe_isolated_member_db,
            code_version=F1_TRIAL_CODE_VERSION,
            redis_client=fake_redis,
            db_query=fake_select,
            window_s=0.0,
            worker_wait_s=0.1,
            poll_interval_s=0.02,
            record_detection_fn=lambda **_kw: "inc-f1-timeout",
        )
    # Lock and trial cache must be fully cleaned up even on timeout/exception.
    assert fake_redis.store == {}
