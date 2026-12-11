"""One conversation preserves selection and polls the accepted route."""

import pytest

from agents.conversation_memory import ConversationMemory
from agents.roles.festival import FestivalAgent
from agents.roles.route import RouteAgent
from agents.roles.supervisor import SupervisorAgent, SupervisorRequest
from agents.user_handoff import run_user_handoff


@pytest.mark.parametrize("status,valid,outcome", [
    ("processing", False, "pending"),
    ("ready", True, "answered"),
    ("unavailable", False, "unavailable"),
])
def test_selection_route_and_followup_share_verified_ids(status, valid, outcome):
    calls = []

    def tool(name, args):
        calls.append((name, args))
        if name == "get_festival":
            return {"ok": True, "data": {
                "festival_id": "fst_123456", "name": "축제", "source": "official",
                "last_synced_at": "2026-12-11T10:00:00+09:00",
            }}
        if name == "request_return_route":
            return {"ok": True, "data": {
                "route_request_id": "rr_123456", "route_status": "queued",
            }}
        return {"ok": True, "data": {
            "route_request_id": args["route_request_id"], "route_status": status,
            "completed_valid_route": valid,
        }}

    supervisor = SupervisorAgent(FestivalAgent(tool), RouteAgent(tool))
    selected = supervisor.run(SupervisorRequest("detail", festival_id="fst_123456"),
                              ConversationMemory())
    assert selected.memory.festival_id == "fst_123456"
    missing = run_user_handoff(supervisor, "귀가 길 알려줘", selected.memory)
    assert missing.outcome == "clarification_needed"
    assert len(calls) == 1
    queued = run_user_handoff(supervisor, "귀가 길 알려줘", selected.memory,
                              destination={"query": "서울역"})
    assert queued.outcome == "pending"
    followup = run_user_handoff(supervisor, "상태 확인", queued.memory,
                                route_request_id=queued.route_request_id)
    assert followup.outcome == outcome
    assert followup.memory.festival_id == "fst_123456"
    assert calls[1][1]["festival_id"] == "fst_123456"
    assert calls[2] == ("get_route_request_status", {"route_request_id": "rr_123456"})
    assert [name for name, _ in calls].count("request_return_route") == 1
