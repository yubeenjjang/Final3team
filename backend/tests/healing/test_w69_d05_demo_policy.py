"""W69-D05: isolated festival provider demos retain their policy gate."""

from datetime import datetime, timezone

import pytest

from api.healing.policy import W48RecoveryPolicy
from tests.healing.test_w49_w50_step2_execution import ephemeral_postgres_urls, isolated_healing_db


@pytest.fixture
def enabled_lab(monkeypatch):
    for key, value in {"APP_ENV": "local", "HEALING_LAB_ENABLED": "true",
                       "ROUTE_PROVIDER": "mock", "DB_HOST": "db"}.items():
        monkeypatch.setenv(key, value)


def evaluate(demo, *, injected=True, code_version="festival-provider-demo",
             domain=None, failures=None, route_p95=4000, route_seconds=30):
    incident = {
        "incident_id": "inc_demo", "failure_domain": domain or (
            "route_upstream" if demo in {"DEMO_B1", "DEMO_C1"} else "crowd_upstream"),
        "injected_test": injected,
        "before_metrics": {"metrics_baseline": {"festival_demo": demo},
                           "detection": {"failures": failures if failures is not None else {"server_error": 2},
                                         "route_p95_ms": route_p95,
                                         "route_threshold_seconds": route_seconds}},
    }
    result = W48RecoveryPolicy().evaluate(
        incident, {"code_version": code_version}, active=[], attempts_used=0,
        evaluated_at=datetime.now(timezone.utc),
    )
    return {item.action for item in result.allowed}, result


@pytest.mark.parametrize("demo,action", [
    ("DEMO_B1", "fallback_provider_switch"), ("DEMO_B2", "safe_degrade"),
    ("DEMO_C1", "fallback_provider_switch"), ("DEMO_C2", "safe_degrade"),
])
def test_isolated_demo_actions(enabled_lab, demo, action):
    actions, result = evaluate(demo)
    assert actions == {action}
    assert result.allowed[0].preconditions == {"isolated_trial": True}
    assert result.allowed[0].limits["max_minutes"] == 5


@pytest.mark.parametrize("key,value", [
    ("APP_ENV", "prod"), ("HEALING_LAB_ENABLED", "false"),
    ("ROUTE_PROVIDER", "tmap"), ("DB_HOST", "production-db"),
])
def test_demo_action_blocked_outside_explicit_lab(enabled_lab, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    assert evaluate("DEMO_B2")[0] == set()


@pytest.mark.parametrize("override", [
    {"injected": False}, {"code_version": "production"},
    {"domain": "internal_route"}, {"failures": {"server_error": 1}},
    {"route_p95": 2999}, {"route_seconds": 29},
])
def test_unqualified_incident_cannot_gain_demo_action(enabled_lab, override):
    assert evaluate("DEMO_C2", **override)[0] == set()


def test_b2_local_trial_reaches_limited_operation(
    enabled_lab, isolated_healing_db, monkeypatch,
):
    from api.healing.local_recovery_trial import LocalRecoveryTrial
    from api.services import healing

    monkeypatch.setenv("FESTIVAL_DATA", "mock")
    _, operator_id = isolated_healing_db
    trial = LocalRecoveryTrial(scenario="DEMO_B2", duration_s=120,
                               judge_mode="rules", skip_warning=True)
    trial.execute(operator_id)
    snapshot = trial.snapshot()
    assert snapshot["status"] == "completed", snapshot
    assert snapshot["recovery_hold"] is None
    detail = healing.incident_detail(snapshot["incident_id"])
    assert detail.status == "closed"
    assert detail.final_mode == "degraded"
    assert detail.recovery_plans[-1]["action"] == "safe_degrade"
    assert detail.recovery_attempts[-1]["validation_result"] == "improved"
    assert detail.status_history[-1]["to"] == "closed"
    assert {"diagnosis_recorded", "reserved", "applied", "validated", "closed"}.issubset(
        {event["note"] for event in detail.status_history})
    assert 30 <= (detail.closed_at - detail.detected_at).total_seconds() <= 50
