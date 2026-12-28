"""Copy into dd6a666c backend/tests/healing/test_dayoung_wallclock.py.

Real elapsed time, fixed judges and synthetic metrics. No live model or route API.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from redis.asyncio import Redis

from api.healing.policy import W48RecoveryPolicy
from api.healing.r2_runtime import get_active_r2_toggle
from api.jobs.healing_worker import AutoHealingWorker, W48HealingServiceFacade
from api.services import healing
from tests.healing.test_w49_w50_step2_execution import (
    _window_metric, ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident, _make_fixed_judges
from tests.healing.test_w49_w50_step4_continuous import _incident_counts


def test_real_elapsed_300s_with_fixed_judges_and_synthetic_metrics(isolated_healing_db, ephemeral_redis_url):
    engine, _ = isolated_healing_db
    incident_id, _ = _create_live_overload_incident(minutes_ago=180)
    calls = {"diagnosis": 0, "recovery": 0}
    diagnosis, recovery = _make_fixed_judges(calls)
    record = {
        "code_commit": "dd6a666cdf3167846109fb1424571cc96de88f25",
        "mode": "real_elapsed_time_fixed_judges_synthetic_metrics",
        "source": "test fixture, not observed route requests",
        "incident_id": incident_id, "db_migrations": "001-037", "policy": "w48-v1",
        "http_policy_path": False, "live_model_calls": 0, "route_api_calls": 0,
        "normal_sustain_seconds": 300, "max_action_seconds": 360, "redis_safety_ttl_seconds": 420,
        "samples": [], "success": False,
    }

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            active_key = f"policy:route:active:dayoung-wallclock:{uuid4().hex}"
            worker = AutoHealingWorker(
                worker_id="dayoung-wallclock-test", redis=redis,
                diagnosis_judge=diagnosis, recovery_judge=recovery,
                service=W48HealingServiceFacade(policy=W48RecoveryPolicy()),
                active_key=active_key, key_prefix=f"r2:dayoung-wallclock:{uuid4().hex}:",
            )
            submitted = await worker.process_one_incident()
            assert submitted.status == "submitted" and submitted.incident_id == incident_id
            applied = [x for x in await worker.process_pending_reservations() if x.status == "applied"]
            assert len(applied) == 1
            action = applied[0]
            enabled_at = action.enabled_at
            assert enabled_at is not None
            start_monotonic = time.monotonic()
            record.update(attempt_id=action.attempt_id, enabled_at=enabled_at.isoformat(),
                          initial_redis_ttl=await redis.ttl(active_key), calls=calls.copy())
            print(json.dumps({"event": "applied", "enabled_at": record["enabled_at"],
                              "ttl": record["initial_redis_ttl"]}), flush=True)
            start = enabled_at.replace(second=enabled_at.second // 10 * 10, microsecond=0) + timedelta(seconds=10)
            metrics = []
            for index in range(30):
                window_start = start + timedelta(seconds=10 * index)
                window_end = window_start + timedelta(seconds=10)
                target = (window_end - enabled_at).total_seconds() + 0.15
                while time.monotonic() - start_monotonic < target:
                    await asyncio.sleep(min(1, target - (time.monotonic() - start_monotonic)))
                now = datetime.now(timezone.utc)
                assert now >= window_end, "clock/window alignment"
                metrics.append(_window_metric(window_start, phase="after_action", is_mock=False,
                                               p95_ms=850, offered=20, valid=19,
                                               rejections=0, timeouts=0))
                validations = await worker.validate_active_attempts(
                    after_action_metrics=metrics, evaluated_at=now, auto_close=True,
                )
                assert len(validations) == 1
                outcome = validations[0]
                entry = {"window": index + 1, "window_start": window_start.isoformat(),
                         "evaluated_at": now.isoformat(), "elapsed_seconds": round(time.monotonic() - start_monotonic, 3),
                         "status": outcome.status, "final_mode": outcome.final_mode,
                         "healthy_seconds": outcome.outcome.sustained_healthy_s if outcome.outcome else None,
                         "offered_requests": 20, "valid_completed_count": 19, "p95_ms": 850}
                record["samples"].append(entry)
                print(json.dumps(entry), flush=True)
                assert entry["elapsed_seconds"] < 360
                if index < 29:
                    assert outcome.status == "pending"
                else:
                    assert outcome.status == "improved" and outcome.final_mode == "normal_recovered"
                    assert outcome.incident_closed
            assert time.monotonic() - start_monotonic >= 300
            assert await get_active_r2_toggle(redis, now=datetime.now(timezone.utc), active_key=active_key) is None
            detail = healing.incident_detail(incident_id)
            assert detail.status == "closed" and detail.final_mode == "normal_recovered"
            counts = _incident_counts(engine, incident_id)
            assert counts == {"agent_runs": 2, "incident_diagnostics": 1, "recovery_plans": 1,
                              "recovery_reservations": 1, "recovery_attempts": 1}
            assert calls == {"diagnosis": 1, "recovery": 1}
            record.update(success=True, final_mode=detail.final_mode, incident_status=detail.status,
                          final_counts=counts, elapsed_seconds=round(time.monotonic() - start_monotonic, 3),
                          action_restored=True, calls=calls.copy())

    try:
        asyncio.run(run())
    except Exception as error:
        record["error_type"] = type(error).__name__
        raise
    finally:
        Path(os.environ["NOL_HEALING_RESULT"]).write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
