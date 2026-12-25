"""STEP 58-1E startup and terminal secondary response regression."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from agents.roles.route import RouteAgent, RouteRequest
from api import main
from api.services import route_nearby_crowd


@pytest.mark.parametrize("failure", [None, FileNotFoundError, ValueError])
@pytest.mark.parametrize("preload_stage", ["locations", "audit"])
def test_real_api_preloads_before_readiness_and_degrades(monkeypatch, caplog, failure, preload_stage):
    monkeypatch.setattr(main, "uses_real_routes", lambda: True)
    monkeypatch.setattr(main.health, "uses_health_db", lambda: False)
    monkeypatch.setattr(main.traffic_incidents, "utic_enabled", lambda: False)
    monkeypatch.setenv("CROWD_PROVIDER", "mock")
    began, release = Event(), Event()
    calls = []

    def preload(stage):
        calls.append(stage)
        if stage == preload_stage:
            began.set()
            assert release.wait(10)
            if failure:
                raise failure("private local fixture path")

    def check():
        with TestClient(main.app) as client:
            return client.get("/api/v1/health").status_code

    monkeypatch.setattr(main, "prewarm_sdot", lambda: preload("locations"))
    monkeypatch.setattr(route_nearby_crowd, "_cached_sdot_audit", lambda *_: preload("audit"))
    with ThreadPoolExecutor(1) as threads:
        ready = threads.submit(check)
        try:
            assert began.wait(10)
            assert not ready.done()
        finally:
            release.set()
        assert ready.result(timeout=10) == 200
    assert calls == (["locations"] if failure and preload_stage == "locations" else ["locations", "audit"])
    assert ("S-DoT startup preload unavailable" in caplog.text) == (failure is not None)
    assert "private local fixture path" not in caplog.text


def test_secondary_failure_ends_route_agent_lookup_without_a04_resubmit():
    calls = []

    def call(tool, args):
        calls.append((tool, args))
        data = {"route_request_id": "rr_fixture"}
        if tool == "request_return_route":
            return {"ok": True, "data": {**data, "route_status": "queued"}}
        return {"ok": True, "data": {**data, "route_status": "unavailable",
            "error": {"code": "ROUTE_SECONDARY_SYNC_ONLY", "retryable": True}}}

    agent = RouteAgent(call)
    pending = agent.request(RouteRequest("festival_fixture", {"query": "fixture"}))
    assert pending.outcome == "pending"
    end = agent.check_status(pending.route_request_id)
    assert end.outcome == "unavailable"
    assert "귀가 경로를 확인할 수 없습니다" in end.answer
    assert end.evidence["error_code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert [name for name, _ in calls] == ["request_return_route", "get_route_request_status"]
