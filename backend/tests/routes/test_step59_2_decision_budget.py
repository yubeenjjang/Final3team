"""Offline deadline checks inside the existing crowd evaluation loops."""

from time import monotonic, sleep

import pytest

from api.services import route_step47_multisource_selection as selector
from api.services.route_crowding_v2 import evaluate_crowd_v2
from api.services.route_decision_budget import checkpoint, decision_budget


def test_expired_candidate_loop_stops_and_context_does_not_leak():
    candidates = [{"candidate_id": f"c{i}", "duration_min": 20,
                   "transfers": 0, "legs": [{"mode": "walk"}]}
                  for i in range(100)]
    with decision_budget(monotonic() - 0.01):
        with pytest.raises(TimeoutError, match="crowd_decision_budget_exhausted"):
            evaluate_crowd_v2(candidates, [], [], evidence_kind="synthetic")
    checkpoint()
    result = evaluate_crowd_v2(candidates[:1], [], [], evidence_kind="synthetic")
    assert result["crowd_comparison_status"] == "insufficient"


def test_selector_checks_after_a_slow_stage(monkeypatch):
    def slow_bus(*_args, **_kwargs):
        sleep(0.03)
        return {}

    # A stage boundary is cooperative; a blocked call cannot be preempted.
    monkeypatch.setattr(selector, "evaluate_bus_dual_track", slow_bus)
    candidate = {"candidate_id": "c1", "duration_min": 20, "transfers": 0,
                 "legs": [{"mode": "walk", "duration_min": 20}]}
    with decision_budget(monotonic() + 0.01):
        with pytest.raises(TimeoutError, match="crowd_decision_budget_exhausted"):
            selector.select_less_crowded_candidate([candidate])
