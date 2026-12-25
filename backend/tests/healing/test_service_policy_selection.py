"""Service admission retains W48 validation except for explicit local trials."""

import pytest

from api.services import healing
from tests.healing.test_w49_w50_step1 import _sample_incident


@pytest.fixture
def local_lab(monkeypatch):
    for key, value in {"APP_ENV": "local", "HEALING_LAB_ENABLED": "true",
                       "ROUTE_PROVIDER": "mock", "DB_HOST": "db"}.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def evaluate(monkeypatch):
    monkeypatch.setattr(healing.store, "policy_state", lambda *a, **k: ([], 0, 0))

    def run(incident, simulation, policy=None):
        monkeypatch.setattr(healing.store, "simulation", lambda *a: simulation)
        return healing.HealingService(policy or healing.W48RecoveryPolicy())._evaluate(
            object(), incident,
        )[0]

    return run


@pytest.mark.parametrize("change", [
    {}, {"sample_count": 1}, {"upstream_status": "degraded"},
    {"failure_domain": "route_upstream"}, {"failure_domain": "crowd_upstream"},
])
def test_injected_incidents_keep_w48_validation(local_lab, evaluate, change):
    incident = _sample_incident(injected_test=True, **change)
    incident["simulation_id"] = "sim_load"
    # A marker alone must not grant a local trial action.
    incident["before_metrics"]["metrics_baseline"] = {"festival_demo": "DEMO_B1"}
    simulation = {"scenario": "unique_keys", "code_version": "test"}
    actual = evaluate(incident, simulation)
    expected = healing.W48RecoveryPolicy().evaluate(
        incident, simulation, active=[], attempts_used=0, evaluated_at=actual.evaluated_at,
    )
    assert actual == expected


@pytest.mark.parametrize("version,scenario,domain,action", [
    ("local-live-trial", "duplicate_keys", "internal_route", "singleflight_enable"),
    ("local-live-trial", "unique_keys", "internal_route", "bounded_queue_adjust"),
    ("local-crowd-trial", "mixed", "crowd_upstream", "bounded_retry"),
    ("local-compound-trial", "mixed", "crowd_upstream", "safe_degrade"),
])
def test_explicit_legacy_trials_remain_available(local_lab, evaluate, version, scenario, domain, action):
    incident = _sample_incident(injected_test=True, failure_domain=domain)
    incident["simulation_id"] = "sim_local"
    incident["before_metrics"]["metrics_baseline"] = {"p95_ms": 100}
    incident["before_metrics"]["detection"].update(
        failures={"server_error": 2}, route_p95_ms=4000, route_threshold_seconds=30,
    )
    result = evaluate(incident, {"scenario": scenario, "code_version": version})
    assert action in {item.action for item in result.allowed}


@pytest.mark.parametrize("key,value", [
    ("APP_ENV", "prod"), ("HEALING_LAB_ENABLED", "false"),
    ("ROUTE_PROVIDER", "real"), ("DB_HOST", "not-local"),
])
def test_legacy_trial_actions_require_local_lab(local_lab, evaluate, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    incident = _sample_incident(injected_test=True)
    incident["simulation_id"] = "sim_local"
    result = evaluate(incident, {"scenario": "duplicate_keys", "code_version": "local-live-trial"})
    assert result.allowed == []


@pytest.mark.parametrize("subclass", [False, True])
def test_policy_revision_is_never_replaced_even_for_local_trial(local_lab, evaluate, subclass):
    class RevisedPolicy(healing.W48RecoveryPolicy):
        def evaluate(self, *args, **kwargs):
            return super().evaluate(*args, **kwargs).model_copy(update={"policy_version": "w48-v2"})

    incident = _sample_incident(injected_test=True)
    incident["simulation_id"] = "sim_local"
    result = evaluate(
        incident, {"scenario": "duplicate_keys", "code_version": "local-live-trial"},
        RevisedPolicy() if subclass else healing.W48RecoveryPolicy(policy_version="w48-v2"),
    )
    assert result.policy_version == "w48-v2"
    assert result.allowed == []
