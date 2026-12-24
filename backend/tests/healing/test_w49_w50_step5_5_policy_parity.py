"""HTTP A18 and the dedicated worker evaluate the same W48 incident state."""

from contextlib import contextmanager
from copy import deepcopy
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api.auth.tokens import AccessClaims
from api.deps import CurrentUser, get_current_user
from api.main import app
from api.jobs.healing_worker import W48HealingServiceFacade
from api.services import healing
from tests.healing.test_w49_w50_step1 import _sample_incident
from tests.healing.test_w49_w50_step2_execution import ephemeral_postgres_urls, isolated_healing_db  # noqa: F401
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident


@pytest.mark.parametrize("change,allowed", [
    ({}, True),
    ({"upstream_status": "degraded"}, False),
    ({"sample_count": 12}, False),
    ({"duplicate_ratio": 0.7}, False),
])
def test_http_and_worker_a18_match_for_same_incident(monkeypatch, change, allowed):
    incident = deepcopy(_sample_incident(**change))
    incident["status"] = "open"
    incident["simulation_id"] = None

    @contextmanager
    def transaction(*, read_only=False):
        yield object()

    monkeypatch.setattr(healing.store, "transaction", transaction)
    monkeypatch.setattr(healing, "_require_incident", lambda db, incident_id: incident)
    monkeypatch.setattr(healing.store, "policy_state", lambda db, incident_id, exclude="": ([], 0, 0))
    monkeypatch.setattr(healing.store, "simulation", lambda db, simulation_id: None)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        AccessClaims(uuid4(), "test", 0), "operator", True,
    )
    try:
        http = TestClient(app).get(f"/api/v1/admin/incidents/{incident['incident_id']}/allowed-actions")
        assert http.status_code == 200
        worker = W48HealingServiceFacade().allowed_actions(incident["incident_id"])
        http_policy = http.json()
        worker_policy = worker.model_dump(mode="json")
        # evaluated_at is sampled separately in each call.
        http_policy.pop("evaluated_at")
        worker_policy.pop("evaluated_at")
        assert http_policy == worker_policy
        assert ("bounded_queue_adjust" in [item["action"] for item in http_policy["allowed"]]) is allowed
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_http_and_worker_policy_settings_use_same_environment(monkeypatch):
    monkeypatch.setenv("HEALING_R2_MAX_CONCURRENCY", "7")
    monkeypatch.setenv("ROUTE_QUEUE_MAX", "60")
    from api.healing.policy import W48RecoveryPolicy

    http_policy = W48RecoveryPolicy()
    worker_policy = W48RecoveryPolicy()
    assert (http_policy.max_concurrency, http_policy.queue_max) == (7, 60)
    assert (worker_policy.max_concurrency, worker_policy.queue_max) == (7, 60)


def test_http_a18_a19_and_worker_claim_share_policy_on_disposable_db(isolated_healing_db):
    _, operator_id = isolated_healing_db
    incident_id, _ = _create_live_overload_incident()
    worker = W48HealingServiceFacade()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        AccessClaims(operator_id, "test", 0), "operator", True,
    )
    try:
        client = TestClient(app)
        url = f"/api/v1/admin/incidents/{incident_id}"
        http_allowed = client.get(f"{url}/allowed-actions")
        assert http_allowed.status_code == 200
        assert http_allowed.json()["allowed"] == worker.allowed_actions(incident_id).model_dump(mode="json")["allowed"]
        refs = healing.incident_detail(incident_id).detection["evidence_refs"]
        body = {"decision": "select", "action": "bounded_queue_adjust",
                "reasons": ["W48 내부 지연과 정상 상류 확인"], "rejected_actions": [],
                "evidence_refs": refs}
        key = str(uuid4())
        submitted = client.post(f"{url}/recovery-plans", json=body, headers={"Idempotency-Key": key})
        assert submitted.status_code == 202
        attempt_id = submitted.json()["attempt_id"]
        assert attempt_id
        repeated = client.post(f"{url}/recovery-plans", json=body, headers={"Idempotency-Key": key})
        assert repeated.status_code == 202 and repeated.json()["attempt_id"] == attempt_id
        assert worker.claim_reservation(attempt_id)["status"] == "claimed"
        blocked = client.post(f"{url}/recovery-plans", json=body,
                              headers={"Idempotency-Key": str(uuid4())})
        assert blocked.status_code == 409
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_demo_policy_remains_available(monkeypatch):
    for key, value in {"APP_ENV": "local", "HEALING_LAB_ENABLED": "true",
                       "ROUTE_PROVIDER": "mock", "DB_HOST": "db"}.items():
        monkeypatch.setenv(key, value)
    incident = _sample_incident()
    incident["status"] = "open"
    incident["injected_test"] = True
    incident["simulation_id"] = "sim_demo"
    incident["failure_domain"] = "route_upstream"
    incident["before_metrics"]["metrics_baseline"] = {"festival_demo": "DEMO_B1"}
    incident["before_metrics"]["detection"]["failures"] = {"server_error": 2}

    @contextmanager
    def transaction(*, read_only=False):
        yield object()

    monkeypatch.setattr(healing.store, "transaction", transaction)
    monkeypatch.setattr(healing, "_require_incident", lambda db, incident_id: incident)
    monkeypatch.setattr(healing.store, "policy_state", lambda db, incident_id, exclude="": ([], 0, 0))
    monkeypatch.setattr(healing.store, "simulation", lambda db, simulation_id: {"code_version": "festival-provider-demo"})
    allowed = healing.healing_service.allowed_actions(incident["incident_id"])
    assert "fallback_provider_switch" in [item.action for item in allowed.allowed]
