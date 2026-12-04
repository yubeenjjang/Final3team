"""Authenticated cache bypass stays limited to explicit crowd rechecks."""

from agents.tools import FESTIVAL_TOOLS, ToolExecutor


def test_recheck_sends_token_only_for_cache_bypass(monkeypatch):
    monkeypatch.setenv("CROWD_RECHECK_TOKEN", "test-recheck-token")
    requests = []

    def transport(request, timeout_s):
        requests.append(request)
        return 200, {}, {"status": "ok"}

    executor = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=transport)
    ordinary = executor.execute("get_crowd", {"festival_id": "fst_123456"})
    recheck = executor.execute("get_crowd", {"festival_id": "fst_123456", "recheck": True})

    assert ordinary["ok"] and recheck["ok"]
    assert len(requests) == 2
    assert requests[0].full_url.endswith("/festivals/fst_123456/crowd")
    assert requests[0].get_header("X-crowd-recheck-token") is None
    assert requests[1].full_url.endswith("/festivals/fst_123456/crowd?recheck=true")
    assert requests[1].get_header("X-crowd-recheck-token") == "test-recheck-token"


def test_missing_token_never_calls_recheck_endpoint(monkeypatch):
    monkeypatch.delenv("CROWD_RECHECK_TOKEN", raising=False)

    def forbidden_transport(request, timeout_s):
        raise AssertionError("network request must not be made")

    executor = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=forbidden_transport)
    result = executor.execute("get_crowd", {"festival_id": "fst_123456", "recheck": True})

    assert result["ok"] is False
    assert result["error"]["code"] == "CROWD_RECHECK_NOT_CONFIGURED"
