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


def test_transport_exception_text_never_escapes_route_boundary():
    marker = "SYNTHETIC_TOKEN_AND_DESTINATION"

    def broken(*_):
        raise RuntimeError(marker)

    route = RouteAgent(broken)
    for result in (route.check_status("rr_123456"),
                   route.request(RouteRequest("fst_123456", {"query": marker}))):
        assert result.outcome == "unavailable"
        assert result.evidence["error_code"] == "TOOL_UNAVAILABLE"
        assert marker not in repr(result)


def test_destination_lookup_exception_never_reaches_supervisor(monkeypatch):
    from unittest.mock import Mock
    from agents.supervisor_runner import SupervisorWorkerRunner
    from test_supervisor_runner import job

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    marker = "SYNTHETIC_TOKEN_AND_DESTINATION"
    supervisor = Mock()
    lookup = Mock(side_effect=RuntimeError(marker))
    result = SupervisorWorkerRunner(supervisor, Mock(), destination_for=lookup).run(
        job("귀가 길 알려줘"), Mock())
    assert result.error_code == "DESTINATION_UNAVAILABLE"
    assert result.retryable is True
    assert marker not in result.model_dump_json()
    supervisor.run.assert_not_called()


def test_malformed_route_response_is_a_fixed_failure():
    for value in (None, [], "SYNTHETIC_PRIVATE_VALUE"):
        route = RouteAgent(lambda *_, value=value: value)
        result = route.check_status("rr_123456")
        assert result.outcome == "unavailable"
        assert result.evidence["error_code"] == "INVALID_TOOL_RESPONSE"
        assert "SYNTHETIC_PRIVATE_VALUE" not in repr(result)
