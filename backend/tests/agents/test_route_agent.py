"""A04/A05 metadata interpretation; route body never enters agent evidence."""

import unittest

from agents.roles.route import RouteAgent, RouteRequest
from agents.tools import ROUTE_TOOLS, ToolExecutor


class RouteAgentTests(unittest.TestCase):
    def test_historical_first_boarding_proposal_uses_backend_id_only(self):
        data = {"route_request_id": "RR01", "route_status": "ready",
                "completed_valid_route": True, "provider": "mock",
                "route_candidates": [{"candidate_id": "c1"}, {"candidate_id": "c2"}],
                "multisource_initial_experiment": {
                    "experimental_candidate_id": "c1", "scope": "historical_first_boarding_only"}}
        result = RouteAgent._interpret({"ok": True, "data": data}, "request_return_route")
        self.assertIn("1번 경로", result.answer)
        self.assertIn("전체 경로 혼잡 추천은 아닙니다", result.answer)
        self.assertEqual(result.evidence["multisource_initial_experiment"]["experimental_candidate_id"], "c1")
        data["multisource_initial_experiment"]["experimental_candidate_id"] = "foreign"
        assert "과거 평균 범위" not in RouteAgent._interpret({"ok": True, "data": data}, "request_return_route").answer

    def test_ready_exposes_provenance_without_route_body(self):
        def call(name, args):
            self.assertEqual(name, "request_return_route")
            self.assertEqual(args["festival_id"], "F01")
            return {"ok": True, "data": {
                "route_request_id": "RR01", "route_status": "ready",
                "completed_valid_route": True, "provider": "tmap",
                "queried_at": "2026-11-27T10:00:00+09:00", "is_mock": False,
                "route_candidates": [{"secret_path": [1, 2]}],
            }}

        result = RouteAgent(call).request(RouteRequest("F01", {"query": "서울역"}))
        self.assertEqual(result.outcome, "answered")
        self.assertEqual(result.route_request_id, "RR01")
        self.assertIn("tmap", result.answer)
        self.assertIn("2026-11-27", result.answer)
        self.assertNotIn("route_candidates", str(result))
        self.assertNotIn("secret_path", str(result))

    def test_queued_is_pending_and_status_can_finish(self):
        calls = []

        def call(name, args):
            calls.append(name)
            if name == "request_return_route":
                return {"ok": True, "data": {"route_request_id": "RR01", "route_status": "queued",
                                              "completed_valid_route": False, "retry_after_s": 2}}
            self.assertEqual(args, {"route_request_id": "RR01"})
            return {"ok": True, "data": {"route_request_id": "RR01", "route_status": "ready",
                                          "completed_valid_route": True, "provider": "kakao",
                                          "queried_at": "2026-11-27T10:01:00+09:00"}}

        agent = RouteAgent(call)
        pending = agent.request(RouteRequest("F01", {"query": "서울역"}))
        self.assertEqual(pending.outcome, "pending")
        self.assertEqual(pending.evidence["retry_after_s"], 2)
        self.assertEqual(agent.check_status(pending.route_request_id).outcome, "answered")
        self.assertEqual(calls, ["request_return_route", "get_route_request_status"])

    def test_failure_states_are_not_success(self):
        for status, code, phrase in (
            ("unavailable", "ROUTE_NO_RESULT", "찾지 못했습니다"),
            ("timed_out", "ROUTE_TIMEOUT", "초과"),
            ("rejected", "ROUTE_OVERLOADED", "요청이 몰려"),
        ):
            with self.subTest(status=status):
                agent = RouteAgent(lambda *_: {"ok": True, "data": {
                    "route_request_id": "RR01", "route_status": status,
                    "completed_valid_route": False, "error": {"code": code}}})
                result = agent.request(RouteRequest("F01", {"query": "서울역"}))
                self.assertEqual(result.outcome, "unavailable")
                self.assertIn(phrase, result.answer)
                self.assertEqual(result.evidence["error_code"], code)

    def test_missing_input_does_not_call_tool(self):
        agent = RouteAgent(lambda *_: self.fail("tool must not run"))
        self.assertEqual(agent.request(RouteRequest("", {"query": "서울역"})).outcome, "clarification_needed")
        self.assertEqual(agent.request(RouteRequest("F01", {})).outcome, "clarification_needed")

    def test_ready_without_valid_route_is_not_answered(self):
        agent = RouteAgent(lambda *_: {"ok": True, "data": {
            "route_request_id": "RR01", "route_status": "ready", "completed_valid_route": False}})
        self.assertEqual(agent.request(RouteRequest("F01", {"query": "서울역"})).outcome, "unavailable")

    def test_shared_executor_keeps_poll_token_private(self):
        requests = []

        def transport(request, _timeout):
            requests.append(request)
            if request.get_method() == "POST":
                return 202, {}, {"route_request_id": "RR01", "route_status": "queued",
                                 "route_access_token": "private-token", "retry_after_s": 2,
                                 "completed_valid_route": False}
            self.assertEqual(request.get_header("X-route-access-token"), "private-token")
            return 200, {}, {"route_request_id": "RR01", "route_status": "ready",
                             "completed_valid_route": True, "provider": "tmap",
                             "queried_at": "2026-11-27T10:00:00+09:00",
                             "route_candidates": [{"path": [[37.0, 127.0]]}]}

        executor = ToolExecutor("https://example.test/api/v1", ROUTE_TOOLS, transport=transport)
        agent = RouteAgent(lambda name, args: executor.execute(
            name, args, operation_id="route-operation-1" if name == "request_return_route" else None))
        pending = agent.request(RouteRequest("F01", {"query": "서울역"}))
        ready = agent.check_status(pending.route_request_id)
        self.assertEqual((pending.outcome, ready.outcome), ("pending", "answered"))
        self.assertNotIn("private-token", str(pending) + str(ready))
        self.assertNotIn("route_candidates", str(ready))
        self.assertEqual(len(requests), 2)

    def test_shared_executor_synchronous_ready_retains_only_provenance(self):
        def transport(request, _timeout):
            self.assertEqual(request.get_method(), "POST")
            self.assertTrue(request.full_url.endswith("/routes/return"))
            return 200, {"X-Route-Access-Token": "private-token"}, {
                "route_request_id": "RR01", "route_status": "ready",
                "completed_valid_route": True, "provider": "tmap",
                "queried_at": "2026-11-30T12:00:00+09:00", "is_mock": False,
                "route_candidates": [{"path": "private-route-body"}],
            }

        executor = ToolExecutor("https://example.test/api/v1", ROUTE_TOOLS, transport=transport)
        agent = RouteAgent(lambda name, args: executor.execute(
            name, args, operation_id="route-operation-ready"))
        result = agent.request(RouteRequest("F01", {"query": "서울역"}))
        self.assertEqual(result.outcome, "answered")
        self.assertEqual(result.used_tools, ["request_return_route"])
        self.assertEqual(result.evidence["provider"], "tmap")
        self.assertEqual(result.evidence["queried_at"], "2026-11-30T12:00:00+09:00")
        self.assertIn("출처: tmap", result.answer)
        self.assertIn("조회 시각", result.answer)
        self.assertNotIn("private-token", str(result))
        self.assertNotIn("private-route-body", str(result))

    def test_shared_executor_failed_routes_keep_error_codes(self):
        for status, code, phrase in (
            ("unavailable", "ROUTE_NO_RESULT", "찾지 못했습니다"),
            ("timed_out", "ROUTE_TIMEOUT", "초과"),
        ):
            with self.subTest(status=status):
                def transport(_request, _timeout):
                    return 200, {}, {
                        "route_request_id": "RR01", "route_status": status,
                        "completed_valid_route": False,
                        "error": {"code": code, "message": "supplier detail"},
                        "route_candidates": [{"path": "private-route-body"}],
                    }

                executor = ToolExecutor("https://example.test/api/v1", ROUTE_TOOLS,
                                        transport=transport)
                agent = RouteAgent(lambda name, args: executor.execute(
                    name, args, operation_id="route-operation-failure"))
                result = agent.request(RouteRequest("F01", {"query": "서울역"}))
                self.assertEqual(result.outcome, "unavailable")
                self.assertEqual(result.evidence["error_code"], code)
                self.assertIn(phrase, result.answer)
                self.assertNotIn("supplier detail", str(result))
                self.assertNotIn("private-route-body", str(result))


if __name__ == "__main__":
    unittest.main()



def test_route_agent_exposes_selected_historical_profile():
    profile = {"status": "partial", "source": "seoul_metro_2026_q3_historical", "legs": [
        {"leg_index": 0, "slots": [{"time_slot": "8시00분", "value_pct": 48.5}]}]}
    def call(name, arguments):
        assert name == "get_route_request_status"
        assert arguments == {"route_request_id": "RR01", "candidate_id": "c1"}
        return {"ok": True, "data": {"route_request_id": "RR01", "route_status": "ready",
                                    "subway_onboard_reference": profile}}

    result = RouteAgent(call).check_status("RR01", "c1")
    assert result.outcome == "answered"
    assert result.evidence["subway_onboard_reference"] == profile
    assert "과거" in result.answer


def test_agent_names_only_confirmed_historical_directions():
    historical = {"status": "partial", "legs": [
        {"status": "unmatched", "board_station": "미확인역"},
        {"status": "partial", "board_station": "충무로", "direction": "하선",
         "profiles": [{"day_kind": "일요일", "slots": []}]},
    ]}
    agent = RouteAgent(lambda *_: {"ok": True, "data": {
        "route_status": "ready", "route_request_id": "RR01", "subway_onboard_reference": historical,
    }})
    answer = agent.check_status("RR01", "c1").answer
    assert "충무로 하선" in answer and "일요일" in answer and "실시간 정보가 아닙니다" in answer
    assert "미확인역" not in answer and "미확정" in answer


def test_manual_first_boarding_comparison():
    from api.services.subway_onboard_reference import selected_reference
    def candidate(cid,a,b):
        return dict(candidate_id=cid, duration_min=31, transfers=0, legs=[
            dict(mode="subway",line="1호선",stops=[dict(name=a),dict(name=b)])])
    a,b = candidate("a","서울역","시청"),candidate("b","시청","종각")
    profile = selected_reference(a,[a,b])
    agent = RouteAgent(lambda *args: {"ok":True,"data":{"route_request_id":"r","route_status":"ready",
                                                        "subway_onboard_reference":profile}})
    assert "61.8%" not in agent.check_status("r","a").answer
    answer = agent.check_status("r","a",comparison_slot="평일 8시00분").answer
    assert "61.8% (비교 중 최저)" in answer and "76.6%" in answer



def test_canonical_decision_validates_selection_and_mock_before_describing_candidate():
    decision = {
        "schema_version": "crowd-d-v1", "crowd_recommendation_mode": "historical_subway_conditional",
        "selection_status": "selected", "selected_candidate_id": "c2",
    }
    data = {
        "route_request_id": "RR01", "route_status": "ready", "completed_valid_route": True,
        "route_candidates": [{"candidate_id": "c1"}, {"candidate_id": "c2"}],
        "crowd_decision": decision,
        "observation_decision": {"scope": "observed_segments", "message": "구형 추천"},
    }

    def answer(**metadata):
        return RouteAgent._interpret({"ok": True, "data": data, **metadata}, "request_return_route").answer

    assert "과거 지하철 통계 기준 2번 경로" in answer()
    assert "구형 추천" not in answer()
    assert "2번 경로" not in answer(is_mock=True)
    decision["selection_status"] = "withheld"
    assert "혼잡 적음 추천을 보류했습니다" in answer()
    assert "2번 경로" not in answer()
