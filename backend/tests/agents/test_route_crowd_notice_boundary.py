"""Bounded crowd diagnostic labels; mock inputs, no route bodies or live calls."""

import pytest

from agents.roles.route import RouteAgent, crowd_decision_notice


def data(**decision):
    return {"route_candidates": [{"candidate_id": "c1"}, {"candidate_id": "c2"}],
            "nearby_crowd_decision": {"status": "unavailable", **decision}}


@pytest.mark.parametrize("diagnostics", [None, "INTERNAL-MARKER", 7, ["INTERNAL-MARKER"]])
def test_invalid_diagnostic_container_keeps_fixed_timeout_notice(diagnostics):
    assert crowd_decision_notice(data(reason="nearby_timeout", diagnostics=diagnostics)) == (
        "경로 응답 시간 안에 혼잡 판단을 완료하지 못했어요.")


@pytest.mark.parametrize("stage", [None, [], {}, 7, "INTERNAL-MARKER"])
def test_unknown_or_invalid_stage_is_not_echoed(stage):
    assert crowd_decision_notice(data(reason="insufficient_sync_time", diagnostics={"stage": stage})) == (
        "경로 응답 시간 안에 혼잡 판단을 완료하지 못했어요.")


@pytest.mark.parametrize("attempts", [None, 7, "INTERNAL-MARKER", {"reason": "detour_exceeded"},
                                      [None, {"reason": []}, {"reason": "INTERNAL-MARKER"}]])
def test_invalid_attempts_are_not_echoed_or_iterated(attempts):
    assert crowd_decision_notice(data(reason="insufficient_connected_facilities",
                                     diagnostics={"supplement_attempts": attempts})) == "혼잡 정보를 확인하기 어려워요."


def test_supplement_reasons_use_only_known_labels_and_deduplicate():
    message = crowd_decision_notice(data(reason="insufficient_connected_facilities", diagnostics={
        "supplement_attempts": [{"reason": "detour_exceeded"}, {"reason": "detour_exceeded"},
                                {"reason": "INTERNAL-MARKER"}, {"reason": "full_route_unverified"}],
    }))
    assert message == "연결이 확인된 비교 경로가 부족해요. 확인 사유: 우회 시간 초과, 전체 경로 연결 미확인."


def test_preload_failure_has_priority_over_generic_timeout():
    assert crowd_decision_notice(data(reason="nearby_timeout", diagnostics={"stage": "live_area_preload"})) == (
        "공식 실시간 혼잡 관측 구역을 준비하지 못해 추천을 보류했어요.")


@pytest.mark.parametrize("stage,label", [("citydata", "실시간 지역 인파 확인"), ("walk", "축제 측 도보 연결 검증")])
def test_known_timeout_stage_has_bounded_label(stage, label):
    assert crowd_decision_notice(data(reason="nearby_timeout", diagnostics={"stage": stage})) == (
        label + " 시간이 부족해 추천을 보류했어요.")


def test_duration_tiebreak_is_not_claimed_as_less_crowded():
    message = crowd_decision_notice(data(status="recommended", recommended_candidate_id="c2",
                                        selection_basis="duration_tiebreak", historical_notice="과거 자료 참고."))
    assert message == "같은 혼잡 등급에서 2번 경로의 전체 소요 시간이 가장 짧아요. 과거 자료 참고."


@pytest.mark.parametrize("basis,label", [("historical_sdot_facility_point", "예상 보행 인파"),
                                        ("historical_subway_onboard", "예상 차내 혼잡")])
def test_historical_scope_and_backend_notice_are_preserved(basis, label):
    message = crowd_decision_notice(data(status="recommended", recommended_candidate_id="c1",
                                        selection_basis=basis, historical_notice="실시간 관측이 아닙니다."))
    assert message.startswith(label + ": 1번 경로")
    assert message.endswith("실시간 관측이 아닙니다.")


def test_mock_mode_never_promotes_historical_recommendation():
    assert crowd_decision_notice(data(status="recommended", recommended_candidate_id="c1",
                                      selection_basis="historical_subway_onboard"), is_mock=True) == (
        "모의 경로에서는 혼잡 적음 추천을 제공하지 않습니다.")


def test_a05_valid_route_survives_bad_crowd_diagnostics_without_retaining_them():
    payload = data(reason="nearby_timeout", diagnostics="INTERNAL-MARKER")
    payload.update(route_request_id="rr_123456", route_status="ready", completed_valid_route=True,
                   crowd_decision={"schema_version": "crowd-d-v1"})
    result = RouteAgent(lambda *args: {"ok": True, "data": payload}).check_status("rr_123456")
    assert result.outcome == "answered"
    assert result.route_request_id == "rr_123456"
    assert "경로 응답 시간 안에 혼잡 판단을 완료하지 못했어요." in result.answer
    assert "INTERNAL-MARKER" not in result.answer
    assert "nearby_crowd_decision" not in result.evidence
