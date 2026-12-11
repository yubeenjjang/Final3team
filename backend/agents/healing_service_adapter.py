"""Read trusted healing service snapshots and prepare a proposal without submission."""

from agents.healing_flow import prepare_route_recovery_from_snapshot


def prepare_a2_with_internal_service(incident_id, *, service,
                                     diagnosis_judge, recovery_judge):
    """Bind the agreed backend service module without importing API/DB at startup.

    service is api.services.healing, supplied by the trusted server caller.
    A19 submission remains the caller's responsibility with an explicit actor.
    """
    def policy(iid):
        value = service.healing_service.allowed_actions(iid)
        return value.model_dump(mode="json")

    return prepare_a2_from_service(
        incident_id, load_observation=service.build_diagnosis_input,
        load_policy=policy, diagnosis_judge=diagnosis_judge,
        recovery_judge=recovery_judge,
    )


def prepare_a2_from_service(incident_id, *, load_observation, load_policy,
                            diagnosis_judge, recovery_judge):
    """Caller owns authenticated service reads; no credentials enter model input.

    load_observation binds A15/A16 database evidence through the server's
    build_diagnosis_input boundary. Policy is reloaded after model judgment.
    """
    def defer(reason):
        return {"decision": "defer", "reason": reason, "diagnosis": None,
                "proposal": None, "a19_body": None}

    if not isinstance(incident_id, str) or not incident_id:
        return defer("invalid_incident")
    try:
        observation = load_observation(incident_id)
        initial = load_policy(incident_id)
    except Exception:
        return defer("service_unavailable")
    if not isinstance(observation, dict) or observation.get("incident_id") != incident_id:
        return defer("invalid_observation")

    # Capture the selected proposal first; fetch current policy only once the
    # Recovery judge has finished, not before its potentially slow model call.
    current = {}
    policy_read_failed = False

    def judged_recovery(context):
        nonlocal policy_read_failed
        proposal = recovery_judge(context)
        try:
            fresh = load_policy(incident_id)
            if not isinstance(fresh, dict):
                raise ValueError("invalid current policy")
        except Exception:
            policy_read_failed = True
            raise
        current.update(fresh)
        return proposal

    result = prepare_route_recovery_from_snapshot(
        observation, initial, current, diagnosis_judge, judged_recovery,
        independent_singleflight_toggle=False,
    )
    if policy_read_failed:
        return {**result, "reason": "policy_refresh_unavailable"}
    return result
