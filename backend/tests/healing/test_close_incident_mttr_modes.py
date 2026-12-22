"""MTTR is recorded only after verified normal recovery."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from api.services import healing


@pytest.mark.parametrize(
    "mode,action,domain,disabled,demo,expected_mttr",
    [
        ("normal_recovered", "bounded_queue_adjust", "internal_route", None, None, 75),
        ("unresolved", "bounded_queue_adjust", "internal_route", True, None, None),
        ("degraded", "safe_degrade", "crowd_upstream", None, None, None),
        ("valid_cache", "valid_cache_serve", "crowd_upstream", None, None, None),
        ("alternate_source", "fallback_provider_switch", "route_upstream", None, "DEMO_B1", None),
    ],
)
def test_close_incident_mttr_by_final_mode(
    monkeypatch, mode, action, domain, disabled, demo, expected_mttr,
):
    detected_at = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
    closed_at = detected_at + timedelta(seconds=75)
    incident = {
        "incident_id": "inc_mttr_modes",
        "status": "validating",
        "detected_at": detected_at,
        "simulation_id": "sim_mttr_modes",
        "injected_test": bool(demo),
        "failure_domain": domain,
        "before_metrics": {
            "detection": {"evidence_refs": ["rqm_before"]},
            "metrics_baseline": {"festival_demo": demo} if demo else {},
        },
    }
    attempt = {
        "validated_at": closed_at,
        "validation_result": "improved",
        "action": action,
        "action_disabled_at": closed_at if disabled else None,
        "after_metrics": {"evidence_refs": ["rqm_after"]},
    }
    captured = []

    @contextmanager
    def transaction():
        yield object()

    monkeypatch.setattr(healing.store, "transaction", transaction)
    monkeypatch.setattr(healing, "_lock_attempt", lambda db, attempt_id: (incident, attempt))
    monkeypatch.setattr(healing.store, "simulation", lambda db, simulation_id: {"code_version": "festival-provider-demo"})
    monkeypatch.setattr(healing.store, "latest_validation", lambda db, incident_id: "ra_mttr_modes")
    monkeypatch.setattr(healing.store, "reservation", lambda db, attempt_id: {"decided_by": "rule_policy"})
    monkeypatch.setattr(healing.store, "add_outcome", lambda db, value: captured.append(value))
    monkeypatch.setattr(healing, "_event", lambda *args: None)

    healing.close_incident(
        "inc_mttr_modes", attempt_id="ra_mttr_modes", closed_at=closed_at,
        final_mode=mode, offered_requests=20, verified_route_count=14,
        ui_data_mode="normal",
    )

    assert len(captured) == 1
    assert captured[0]["mode"] == mode
    assert captured[0]["mttr"] == expected_mttr
