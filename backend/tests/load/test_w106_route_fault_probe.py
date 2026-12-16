"""W106 재현 도구: 장애 종류가 지표에서 구분되고, impact_30s가 Diagnosis 입력 규칙을 지키는지."""

import pytest

from tests.load.w106_route_fault_probe import COUNTS, run


def _check_impact(impact):
    # dayoung agents/healing_input.py `_impact`와 같은 규칙: 완료 표시, 창 3개, 개수 범위, 비율 일치
    assert impact["complete"] is True and len(impact["metric_ids"]) == 3
    offered = impact["offered_requests"]
    assert offered > 0 and all(type(impact[key]) is int and 0 <= impact[key] <= offered for key in COUNTS)
    assert impact["valid_completed_rate"] == pytest.approx(impact["valid_completed_count"] / offered)
    errors = impact["rejections"] + impact["timeouts"] + impact["errors"]
    assert impact["error_rate"] == pytest.approx(errors / offered)
    assert 0 <= impact["duplicate_ratio_lower_bound"] <= 1


@pytest.mark.parametrize("fault, raised, flat", [
    ("upstream_delay", "upstream_p95_ms", "internal_p95_ms"),
    ("internal_delay", "internal_p95_ms", "upstream_p95_ms"),
])
def test_fault_shows_up_only_in_its_own_latency(fault, raised, flat):
    result = run(fault=fault, rps=10, phase_s=1.5, window_s=0.5, fault_delay_s=0.6)
    manifest = result["manifest"]
    assert manifest["simulation_id"].startswith("sim_") and manifest["upstream"] == "mock_adapter"
    assert [w["phase"] for w in result["windows"]] == ["baseline"] * 3 + ["fault"] * 3 + ["after_action"] * 3
    for impact in result["impact_30s"].values():
        _check_impact(impact)

    def worst(phase, name):
        return max(w[name] or 0 for w in result["windows"] if w["phase"] == phase)

    assert worst("fault", raised) > worst("baseline", raised) + 400  # 0.6초 주입이 해당 지연에만 나타남
    assert worst("fault", flat) < worst("baseline", flat) + 200


def test_duplicate_keys_raise_duplicate_lower_bound():
    result = run(fault="upstream_delay", scenario="duplicate_keys", rps=20, phase_s=1.5, window_s=0.5,
                 fault_delay_s=0.2)
    destinations = {row["destination"] for row in result["requests"]}
    assert len(destinations) == 3  # 같은 목적지 3곳을 돌려 쓴다
    assert result["impact_30s"]["baseline"]["duplicate_ratio_lower_bound"] >= 0.5


def test_rejects_out_of_range_settings():
    with pytest.raises(ValueError):
        run(fault="cpu_spike")
    with pytest.raises(ValueError):
        run(fault="upstream_delay", phase_s=10, window_s=10)  # 단계마다 창 3개가 안 됨


def test_fault_ratio_delays_only_part_of_requests_and_records_server_settings():
    result = run(fault="upstream_delay", rps=20, phase_s=1.5, window_s=0.5, fault_delay_s=0.6,
                 fault_ratio=0.5)
    rows = [row for row in result["requests"] if 1.5 <= row["t"] < 3.0]  # 장애 단계에 보낸 요청
    slow = sum(row["completion_ms"] > 500 for row in rows) / len(rows)
    assert 0.2 < slow < 0.8  # 절반 안팎만 느려짐: 완료율 저하 사례를 만들 수 있다
    settings = result["manifest"]["server_settings"]
    assert settings["request_limit_s"] == 10 and settings["queue_depth"].startswith("미확인")
    assert result["manifest"]["fault"]["ratio"] == 0.5


def test_server_compare_aligns_probe_requests_to_server_windows():
    from tests.load.w106_server_compare import compare

    probe = {"manifest": {"simulation_id": "sim_TEST000001", "fault": {}, "started_at": "2026-12-15T00:00:00.100000+00:00"},
             "windows": [{"phase": "baseline", "window_at": "2026-12-15T00:00:00.100000+00:00"}],
             "requests": [{"t": 0.0, "http_status": 202, "route_status": "ready", "valid_route": True, "completion_ms": 80.0},
                          {"t": 5.0, "http_status": 202, "route_status": "processing", "valid_route": False,
                           "completion_ms": 10001.0}]}
    server = [{"metric_id": "rqm_1", "window_at": "2026-12-15T00:00:00+00:00", "offered_requests": 2, "accepted_count": 2,
               "valid_completed_count": 1, "rejections": 0, "timeouts": 1, "errors": 0, "p95_ms": 77.0}]
    result = compare(probe, server)
    assert result["windows_compared"] == 1 and result["windows_counts_match"] == 1
    assert result["windows"][0]["p95_ms"]["receipt_minus_ready"] == 3.0


def test_keeps_polling_while_result_lookup_says_processing():
    # DB 저장소에서는 접수(POST)가 202 queued, 결과 조회(GET)는 처리 중이어도 200 processing을 준다.
    # 첫 조회에서 멈추면 10초 안에 끝난 요청을 시간 초과로 잘못 센다(12/16 W51 시범 실행에서 발견).
    from threading import Lock
    from tests.load.w106_route_fault_probe import _one

    class Reply:
        def __init__(self, code, body):
            self.status_code, self._body, self.headers = code, body, {}

        def json(self):
            return self._body

    replies = iter([Reply(200, {"route_status": "processing"}),
                    Reply(200, {"route_status": "ready", "completed_valid_route": True})])

    class Client:
        def post(self, *_args, **_kwargs):
            return Reply(202, {"route_status": "queued", "route_access_token": "t", "route_request_id": "rr_1"})

        def get(self, *_args, **_kwargs):
            return next(replies)

    row = _one(Client(), lambda: 0.0, {"lat": 37.5, "lng": 126.9}, "fst_000001",
               {"now": 0, "peak": 0, "lock": Lock()})
    assert row["route_status"] == "ready" and row["valid_route"] is True
