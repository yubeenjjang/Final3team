"""A-1/A-2 offline handoff from observed facts to a checked A19 body."""

from agents.healing_flow import prepare_route_recovery_candidate


def incident(*, ratio: float, completed: int, rejections: int, timeouts: int) -> dict:
    return {
        "incident_id": "inc_case", "metric_id": "rqm_case", "sample_count": 60,
        "duplicate_ratio": ratio, "internal_p95_ms": 4100,
        "upstream_p95_ms": 300, "offered_requests": 60,
        "valid_completed_count": completed, "rejections": rejections,
        "timeouts": timeouts,
    }


def policy(*actions: str, denied: list[dict] | None = None) -> dict:
    return {
        "incident_id": "inc_case", "policy_version": "policy-v1",
        "allowed": [{"action": action} for action in actions],
        "not_allowed": denied or [], "active_actions": [],
        "limits": {"max_attempts_per_incident": 3,
                   "attempts_used": 0, "max_active_actions": 1},
    }


def diagnosis(cause: str):
    return lambda context: {
        "cause": cause, "reason": "observed route workload",
        "evidence_refs": [context["metric_id"]],
    }


def recovery(action: str):
    return lambda context: {
        "decision": "select", "action": action,
        "reason": f"select {action} from current policy",
        "evidence_refs": context["evidence_refs"],
    }


def test_a1_same_key_overload_can_prepare_r1_only_with_independent_toggle():
    event = incident(ratio=0.8, completed=10, rejections=10, timeouts=15)
    allowed = policy("singleflight_enable", "bounded_queue_adjust")
    result = prepare_route_recovery_candidate(
        event, allowed, allowed, diagnosis("duplicate_work"),
        recovery("singleflight_enable"), independent_singleflight_toggle=True,
    )
    assert result["decision"] == "candidate"
    assert result["diagnosis"]["impact"]["not_valid_completed_count"] == 50
    assert result["diagnosis"]["impact"]["severity"] == "unclassified"
    assert result["a19_body"] == {
        "decision": "select", "action": "singleflight_enable",
        "reasons": ["select singleflight_enable from current policy"],
        "rejected_actions": [], "evidence_refs": ["rqm_case"],
    }

    disabled = prepare_route_recovery_candidate(
        event, allowed, allowed, diagnosis("duplicate_work"),
        recovery("singleflight_enable"), independent_singleflight_toggle=False,
    )
    assert disabled["decision"] == "defer"
    assert disabled["a19_body"] is None


def test_a2_unique_keys_reject_r1_and_can_prepare_r2():
    event = incident(ratio=0.1, completed=48, rejections=2, timeouts=3)
    denied = [{"action": "singleflight_enable", "reason": "mostly unique route keys"}]
    allowed = policy("bounded_queue_adjust", "safe_degrade", denied=denied)
    rejected = prepare_route_recovery_candidate(
        event, allowed, allowed, diagnosis("capacity"),
        recovery("singleflight_enable"), independent_singleflight_toggle=True,
    )
    assert rejected["decision"] == "defer"
    assert rejected["a19_body"] is None

    result = prepare_route_recovery_candidate(
        event, allowed, allowed, diagnosis("capacity"),
        recovery("bounded_queue_adjust"), independent_singleflight_toggle=True,
    )
    assert result["decision"] == "candidate"
    assert result["proposal"]["rejected_actions"] == denied
    assert result["a19_body"]["action"] == "bounded_queue_adjust"
    assert result["a19_body"]["rejected_actions"] == denied
    assert result["a19_body"]["evidence_refs"] == ["rqm_case"]


def test_a2_widespread_noncompletion_can_prepare_safe_degrade_if_policy_allows():
    event = incident(ratio=0.1, completed=4, rejections=18, timeouts=23)
    allowed = policy("bounded_queue_adjust", "safe_degrade")
    result = prepare_route_recovery_candidate(
        event, allowed, allowed, diagnosis("capacity"), recovery("safe_degrade"),
    )
    assert result["decision"] == "candidate"
    assert result["diagnosis"]["impact"]["valid_completed_rate"] == 4 / 60
    assert result["a19_body"]["action"] == "safe_degrade"


def test_a2_policy_change_after_selection_blocks_a19_body():
    event = incident(ratio=0.1, completed=48, rejections=2, timeouts=3)
    initial = policy("bounded_queue_adjust", "safe_degrade")
    current = {**initial, "allowed": [{"action": "safe_degrade"}],
               "not_allowed": [{"action": "bounded_queue_adjust",
                                "reason": "operator disabled action"}]}
    result = prepare_route_recovery_candidate(
        event, initial, current, diagnosis("capacity"),
        recovery("bounded_queue_adjust"),
    )
    assert result["decision"] == "defer"
    assert result["reason"] == "a18_recheck_rejected"
    assert result["a19_body"] is None


def test_a2_false_duplicate_cause_stops_before_recovery_judge():
    event = incident(ratio=0.1, completed=48, rejections=2, timeouts=3)
    allowed = policy("singleflight_enable", "bounded_queue_adjust")

    def fail(_):
        raise AssertionError("Recovery judge must not run")

    result = prepare_route_recovery_candidate(
        event, allowed, allowed, diagnosis("duplicate_work"), fail,
        independent_singleflight_toggle=True,
    )
    assert result["decision"] == "defer"
    assert result["reason"] == "unsupported_cause"
    assert result["a19_body"] is None
