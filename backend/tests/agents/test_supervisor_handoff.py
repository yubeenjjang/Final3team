"""MA-01 offline handoff: selection, follow-up and route status."""

import unittest

from agents.conversation_memory import ConversationMemory
from agents.roles.festival import FestivalAgent
from agents.roles.route import RouteAgent
from agents.roles.supervisor import SupervisorAgent, SupervisorRequest


FIRST = "fst_123456"
SECOND = "fst_654321"
STAMP = "2026-12-09T10:00:00+09:00"


class SupervisorHandoffTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.bad_detail = False
        self.route_status = "queued"
        self.agent = SupervisorAgent(FestivalAgent(self.call), RouteAgent(self.call))

    def call(self, tool, args):
        self.calls.append((tool, dict(args)))
        festival_id = args.get("festival_id", FIRST)
        if tool == "search_festivals":
            return {"ok": True, "data": {"items": [
                {"festival_id": FIRST, "name": "첫 축제", "source": "official", "last_synced_at": STAMP},
                {"festival_id": SECOND, "name": "둘째 축제", "source": "official", "last_synced_at": STAMP}]}}
        if tool == "get_festival":
            return {"ok": True, "data": {"festival_id": FIRST if self.bad_detail else festival_id,
                    "name": "축제", "source": "official", "last_synced_at": STAMP}}
        if tool == "request_return_route":
            return {"ok": True, "data": {"route_status": self.route_status,
                    "route_request_id": "rr_123", "completed_valid_route": False}}
        if tool == "get_route_request_status":
            return {"ok": True, "data": {"route_status": self.route_status,
                    "route_request_id": args["route_request_id"],
                    "completed_valid_route": self.route_status == "ready"}}
        raise AssertionError(f"unexpected tool: {tool}")

    def test_search_requires_selection_and_explicit_id_is_verified(self):
        searched = self.agent.run(SupervisorRequest("search", query="축제"), ConversationMemory())
        self.assertIsNone(searched.memory.festival_id)
        missing = self.agent.run(SupervisorRequest("route", destination={"station": "home"}), searched.memory)
        self.assertEqual("clarification_needed", missing.outcome)
        self.assertEqual(["search_festivals"], [tool for tool, _ in self.calls])
        selected = self.agent.run(SupervisorRequest("detail", festival_id=SECOND), searched.memory)
        self.assertEqual("answered", selected.outcome)
        self.assertEqual(SECOND, selected.memory.festival_id)

    def test_selected_id_passes_to_route_and_queued_is_pending(self):
        selected = self.agent.run(SupervisorRequest("detail", festival_id=FIRST), ConversationMemory())
        route = self.agent.run(SupervisorRequest("route", destination={"station": "home"}), selected.memory)
        self.assertEqual("pending", route.outcome)
        self.assertEqual("rr_123", route.route_request_id)
        self.assertEqual(FIRST, self.calls[-1][1]["festival_id"])

    def test_mismatched_detail_never_replaces_selection_or_calls_route(self):
        self.bad_detail = True
        previous = ConversationMemory(festival_id=FIRST)
        result = self.agent.run(SupervisorRequest("route", festival_id=SECOND,
                                                   destination={"station": "home"}), previous)
        self.assertEqual("unavailable", result.outcome)
        self.assertEqual(FIRST, result.memory.festival_id)
        self.assertEqual(["get_festival"], [tool for tool, _ in self.calls])

    def test_explicit_change_replaces_prior_id(self):
        result = self.agent.run(SupervisorRequest("route", festival_id=SECOND,
                                                   destination={"station": "home"}),
                                ConversationMemory(festival_id=FIRST))
        self.assertEqual(SECOND, result.memory.festival_id)
        self.assertEqual(SECOND, self.calls[-1][1]["festival_id"])

    def test_invalid_selected_id_never_reaches_route(self):
        result = self.agent.run(SupervisorRequest("route", festival_id="invalid",
                                                   destination={"station": "home"}),
                                ConversationMemory())
        self.assertEqual("unavailable", result.outcome)
        self.assertIsNone(result.memory.festival_id)
        self.assertEqual(["get_festival"], [tool for tool, _ in self.calls])

    def test_ready_without_valid_route_is_unavailable(self):
        self.route_status = "ready"
        result = self.agent.run(SupervisorRequest("route", destination={"station": "home"}),
                                ConversationMemory(festival_id=FIRST))
        self.assertEqual("unavailable", result.outcome)

    def test_pending_route_can_be_checked_without_repeating_request(self):
        memory = ConversationMemory(festival_id=FIRST)
        queued = self.agent.run(SupervisorRequest("route", destination={"station": "home"}), memory)
        self.route_status = "ready"
        ready = self.agent.run(SupervisorRequest("route_status", route_request_id=queued.route_request_id), memory)
        self.assertEqual("answered", ready.outcome)
        self.assertEqual("rr_123", ready.route_request_id)
        self.assertEqual(["request_return_route", "get_route_request_status"],
                         [tool for tool, _ in self.calls])


if __name__ == "__main__":
    unittest.main()
