"""B1 decisions use disposable PostgreSQL/Redis and a dedicated worker."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from api.healing.b1 import prepare_b1_candidate
from api.healing.r2_runtime import get_active_r2_toggle
from api.jobs.healing_worker import AutoHealingWorker
from api.jobs import healing_worker as worker_module
from api.services import healing
from tests.agents.test_healing_input import impact, snapshot
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident


def _policy():
    return {"incident_id": "inc_case", "policy_version": "w48-v1",
            "allowed": [{"action": "bounded_queue_adjust"}], "not_allowed": [],
            "active_actions": [], "limits": {"max_attempts_per_incident": 3,
                                           "attempts_used": 0, "max_active_actions": 1}}


def _observation():
    data = snapshot()
    data["internal_p95_ms"] = 4100
    data["threshold_exceeded_for_s"] = 30
    data["detection"]["threshold_exceeded_for_s"] = 30
    data["impact_30s"] = {**impact(), "duplicate_ratio_lower_bound": 0.1}
    return data


def test_b1_uses_checked_window_and_rechecks_policy():
    data = _observation()
    assert prepare_b1_candidate(data, _policy(), _policy())["a19_body"]["action"] == "bounded_queue_adjust"
    low = deepcopy(data)
    low["detection"]["sample_count"] = low["sample_count"] = 29
    assert prepare_b1_candidate(low, _policy(), _policy())["reason"] == "insufficient_sample"
    changed = deepcopy(_policy())
    changed["allowed"] = []
    assert prepare_b1_candidate(data, _policy(), changed)["reason"] == "policy_rejected"
    missing = deepcopy(data)
    missing["impact_30s"] = {"complete": False}
    assert prepare_b1_candidate(missing, _policy(), _policy())["reason"] == "insufficient_diagnosis"


def test_dedicated_b1_worker_does_not_create_agent_run():
    class Service:
        store = None

        def __init__(self):
            self.submitted = []

        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "claim",
                    "lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)}

        def build_diagnosis_input(self, incident_id):
            return _observation()

        def allowed_actions(self, incident_id):
            return SimpleNamespace(model_dump=lambda **kwargs: _policy())

        def submit_rule_plan(self, incident_id, body, **kwargs):
            self.submitted.append((body, kwargs))
            return {"attempt_id": "ra_rule"}

    service = Service()
    worker = AutoHealingWorker(
        worker_id="b1-only", redis=None, service=service,
        checkpoint_store=worker_module.WorkerCheckpointStore(None),
        diagnosis_judge=lambda _: pytest.fail("B1 called Agent diagnosis"),
        recovery_judge=lambda _: pytest.fail("B1 called Agent recovery"),
        decision_mode="b1",
    )
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.status == "rule_submitted" and receipt.agent_run_id is None
    assert service.submitted[0][0]["action"] == "bounded_queue_adjust"
    assert "agent_run_id" not in service.submitted[0][1]


def test_b1_insufficient_diagnosis_releases_claim_with_reason():
    class Service:
        store = None

        def __init__(self):
            self.releases = []

        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "claim",
                    "lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)}

        def build_diagnosis_input(self, incident_id):
            data = _observation()
            data["internal_p95_ms"] = 38
            return data

        def allowed_actions(self, incident_id):
            return SimpleNamespace(model_dump=lambda **kwargs: _policy())

        def release_incident_claim(self, incident_id, claim_token, *, reason):
            self.releases.append((incident_id, claim_token, reason))

        def submit_rule_plan(self, *args, **kwargs):
            pytest.fail("insufficient diagnosis must not submit R2")

    service = Service()
    worker = AutoHealingWorker(
        worker_id="b1-defer", redis=None, service=service,
        checkpoint_store=worker_module.WorkerCheckpointStore(None),
        diagnosis_judge=lambda _: pytest.fail("B1 called Agent diagnosis"),
        recovery_judge=lambda _: pytest.fail("B1 called Agent recovery"),
        decision_mode="b1",
    )
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.status == "diagnosis_inconclusive"
    assert receipt.detail == "insufficient_diagnosis"
    assert service.releases == [("inc_case", "claim", "b1_deferred:insufficient_diagnosis")]


def test_diagnosis_timeout_is_distinct_from_no_candidate(monkeypatch):
    class Service:
        store = None
        releases = []

        def release_incident_claim(self, incident_id, claim_token, *, reason):
            self.releases.append((incident_id, claim_token, reason))

        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "claim",
                    "lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)}

    monkeypatch.setattr(worker_module, "prepare_healing_job", lambda *args, **kwargs: {
        "decision": "defer", "reason": "judge_unavailable", "diagnosis_record": None,
        "submission_candidate": None,
        "agent_runs": [{"agent_name": "diagnosis", "status": "timeout"}],
    })
    worker = AutoHealingWorker(
        worker_id="agent-timeout", redis=None, service=Service(),
        checkpoint_store=worker_module.WorkerCheckpointStore(None),
        diagnosis_judge=lambda _: None, recovery_judge=lambda _: None,
    )
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.status == "diagnosis_timeout"
    assert worker.service.releases == [("inc_case", "claim", "agent_deferred:no_candidate")]


def test_agent_fallback_respects_shared_time_budget(monkeypatch):
    now = datetime.now(timezone.utc)

    class Service:
        store = None
        releases = []

        def release_incident_claim(self, incident_id, claim_token, *, reason):
            self.releases.append((incident_id, claim_token, reason))

        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "claim",
                    "claimed_at": now - timedelta(seconds=301),
                    "lease_expires_at": now + timedelta(minutes=5)}

        def build_diagnosis_input(self, incident_id):
            pytest.fail("expired fallback must not read B1 evidence")

    monkeypatch.setattr(worker_module, "prepare_healing_job", lambda *args, **kwargs: {
        "decision": "defer", "reason": "judge_unavailable", "diagnosis_record": None,
        "submission_candidate": None, "agent_runs": [],
    })
    worker = AutoHealingWorker(
        worker_id="agent-budget", redis=None, service=Service(),
        checkpoint_store=worker_module.WorkerCheckpointStore(None),
        diagnosis_judge=lambda _: None, recovery_judge=lambda _: None,
        allow_b1_fallback=True, clock=lambda: now,
    )
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.status == "no_candidate"
    assert receipt.detail == "b1_fallback_time_budget_exhausted"
    assert worker.service.releases == [("inc_case", "claim", "agent_deferred:time_budget")]


def test_agent_failure_fallback_submits_rule_plan_without_recovery_agent_id(monkeypatch):
    now = datetime.now(timezone.utc)

    class Service:
        store = None

        def __init__(self):
            self.submitted = []

        def claim_incident_for_agent(self, *args, **kwargs):
            return {"incident_id": "inc_case", "claim_token": "claim", "claimed_at": now,
                    "lease_expires_at": now + timedelta(minutes=5)}

        def build_diagnosis_input(self, incident_id):
            return _observation()

        def allowed_actions(self, incident_id):
            return SimpleNamespace(model_dump=lambda **kwargs: _policy())

        def submit_rule_plan(self, incident_id, body, **kwargs):
            self.submitted.append(kwargs)
            return {"attempt_id": "ra_fallback"}

    monkeypatch.setattr(worker_module, "prepare_healing_job", lambda *args, **kwargs: {
        "decision": "defer", "reason": "judge_unavailable", "diagnosis_record": None,
        "submission_candidate": None, "agent_runs": [],
    })
    service = Service()
    worker = AutoHealingWorker(
        worker_id="agent-fallback", redis=None, service=service,
        checkpoint_store=worker_module.WorkerCheckpointStore(None),
        diagnosis_judge=lambda _: None, recovery_judge=lambda _: None,
        allow_b1_fallback=True, clock=lambda: now,
    )
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.status == "rule_submitted" and receipt.agent_run_id is None
    assert "agent_run_id" not in service.submitted[0]


def test_b1_disposable_worker_records_rule_without_agent_run(isolated_healing_db,
                                                               ephemeral_redis_url):
    engine, _ = isolated_healing_db
    incident_id, _ = _create_live_overload_incident(minutes_ago=25)

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            worker = AutoHealingWorker(
                worker_id="step5-b1-only", redis=redis,
                diagnosis_judge=lambda _: pytest.fail("B1 must not call a model"),
                recovery_judge=lambda _: pytest.fail("B1 must not call a model"),
                decision_mode="b1",
            )
            receipt = await worker.process_one_incident()
            executions = await worker.process_pending_reservations()
            active = await get_active_r2_toggle(redis)
            return receipt, executions, active

    receipt, executions, active = asyncio.run(run())
    assert receipt.status == "rule_submitted" and receipt.agent_run_id is None
    assert any(item.status in {"applied", "already_applied"} for item in executions)
    assert active is not None and active.attempt_id == receipt.attempt_id
    with engine.connect() as db:
        plan = db.execute(text("SELECT decided_by, agent_run_id FROM public.recovery_plans "
                               "WHERE incident_id = :iid"), {"iid": incident_id}).one()
        runs = db.execute(text("SELECT count(*) FROM public.agent_runs WHERE incident_id = :iid"),
                          {"iid": incident_id}).scalar_one()
    assert plan.decided_by == "rule_policy" and plan.agent_run_id is None and runs == 0
    assert healing.incident_detail(incident_id).responder_type == "rule"
