"""Synthetic markers only; no real credentials or destinations."""

from agents.roles.route import RouteRequest, RouteAgent
from agents.roles.supervisor import SupervisorRequest
from agents.healing_input import normalize_diagnosis_snapshot
from test_healing_input import snapshot


def test_request_repr_hides_destination():
    marker = "SYNTHETIC_PRIVATE_DESTINATION"
    assert marker not in repr(RouteRequest("fst_123456", {"query": marker}))
    assert marker not in repr(SupervisorRequest("route", destination={"query": marker}))


def test_diagnosis_snapshot_excludes_credentials_and_destination():
    marker = "SYNTHETIC_PRIVATE_VALUE"
    data = {**snapshot(), "destination": marker, "Authorization": marker,
            "X-Assistant-Internal-Token": marker, "route_body": marker}
    assert marker not in repr(normalize_diagnosis_snapshot(data))


def test_route_error_message_does_not_echo_upstream_private_text():
    marker = "SYNTHETIC_PRIVATE_VALUE"
    route = RouteAgent(lambda *_: {"ok": False, "error": {
        "code": "TOOL_TIMEOUT", "message": marker}, "destination": marker})
    result = route.check_status("rr_123456")
    assert marker not in result.answer
    assert marker not in repr(result.evidence)
