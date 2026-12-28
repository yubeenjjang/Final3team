"""Server-owned Kakao synchronous completion marker and safe fallback tests."""

import json
from contextlib import contextmanager

import pytest

from api.errors import ApiError
from api.jobs import assistant_queue
from api.jobs.assistant_runner import AgentResult, UsedTool, _route_metadata
from api.services import assistant, assistant_internal

ROUTE_ID = "rr_01M835BMB1QD1DFYQEN3GR8FVK"
OTHER_ID = "rr_01M835BMB1QD1DFYQEN3GR8FVL"
VALID_A04 = {
    "route_request_id": ROUTE_ID, "route_status": "ready",
    "completed_valid_route": True, "provider": "kakao", "is_mock": False,
    "route_candidates": [{"candidate_id": "c1", "path": "private-geometry"}],
    "route_access_token": "private-token",
}
MARKER = {"tool": "request_return_route", "ok": True,
          "route_request_id": ROUTE_ID, "completion_kind": "kakao_sync_valid",
          "error_code": None}
SECONDARY_ONLY = {"route_status": "unavailable",
                  "error": {"code": "ROUTE_SECONDARY_SYNC_ONLY"}}


def test_only_valid_a04_post_generates_bounded_completion_metadata():
    metadata = _route_metadata(200, VALID_A04, allow_sync_completion=True)
    assert metadata is not None
    assert metadata["completion_kind"] == "kakao_sync_valid"
    assert metadata["route_request_id"] == ROUTE_ID
    assert "route_candidates" not in metadata
    assert "route_access_token" not in metadata
    assert "private-geometry" not in repr(metadata)

    for change in (
        {"route_status": "queued"}, {"completed_valid_route": False},
        {"provider": "tmap"}, {"is_mock": True},
        {"route_request_id": "forged"}, {"route_request_id": None},
    ):
        assert "completion_kind" not in _route_metadata(
            200, {**VALID_A04, **change}, allow_sync_completion=True,
        )
    assert "completion_kind" not in _route_metadata(202, VALID_A04, allow_sync_completion=True)
    assert "completion_kind" not in _route_metadata(200, VALID_A04)


def test_used_tool_schema_drops_raw_response_and_answer():
    tool = UsedTool(**{**MARKER, "route_candidates": VALID_A04["route_candidates"],
                       "route_access_token": "private-token", "answer": "2번 경로"})
    assert tool.model_dump(exclude_none=True) == {
        "tool": "request_return_route", "ok": True,
        "route_request_id": ROUTE_ID, "completion_kind": "kakao_sync_valid",
    }


@pytest.mark.parametrize("tools,allowed", [
    ([MARKER], True),
    ([], True),  # missing field must fail closed
    ([{**MARKER, "route_request_id": OTHER_ID}], True),
    ([{**MARKER, "completion_kind": None}], True),
    ([{**MARKER, "ok": False}], True),
    ([{**MARKER, "tool": "get_route_request_status"}], True),
    ([MARKER], False),  # failed or late run cannot use a prior marker
])
def test_sync_completion_requires_matching_successful_run(monkeypatch, tools, allowed):
    monkeypatch.setattr(assistant_internal, "_read_return_route",
                        lambda _route_id: (SECONDARY_ONLY, "private-token", "fst_000001"))
    route, token, festival_id = assistant_internal.return_route_status(
        ROUTE_ID, tools, allow_sync_completion=allowed,
    )
    assert festival_id == "fst_000001"
    if tools == [MARKER] and allowed:
        assert route == {"status": "ready", "code": None,
                         "retry_after_s": None, "requery_available": False}
        assert token is None
    else:
        assert route["status"] == "failed"
        assert route["code"] == "ROUTE_SECONDARY_SYNC_ONLY"


def test_expiry_and_foreign_run_failure_precede_completion_marker(monkeypatch):
    def expired(_route_id):
        raise ApiError(401, "UNAUTHORIZED", "expired")

    monkeypatch.setattr(assistant_internal, "_read_return_route", expired)
    route, token, festival_id = assistant_internal.return_route_status(
        ROUTE_ID, [MARKER], allow_sync_completion=True,
    )
    assert route["status"] == "failed" and route["code"] == "ROUTE_ACCESS_EXPIRED"
    assert token is None
    assert festival_id is None

    def forbidden(_route_id):
        raise ApiError(403, "FORBIDDEN", "foreign run")

    monkeypatch.setattr(assistant_internal, "_read_return_route", forbidden)
    route, token, festival_id = assistant_internal.return_route_status(
        ROUTE_ID, [MARKER], allow_sync_completion=True,
    )
    assert route["status"] == "failed" and route["code"] == "FORBIDDEN"
    assert token is None
    assert festival_id is None


def test_followup_without_marker_uses_generic_requery_guidance():
    answer = assistant.route_answer(
        assistant.ROUTE_CHECK_ANSWER,
        {"status": "failed", "code": "ROUTE_SECONDARY_SYNC_ONLY"}, ROUTE_ID, [],
    )
    assert "새 귀가 경로" in answer
    assert "후보" not in answer and "혼잡" not in answer


def test_worker_db_finish_stores_only_generic_answer_and_bounded_tool(monkeypatch):
    saved = {}

    class Result:
        def __init__(self, value):
            self.value = value

        def one_or_none(self):
            return self.value

        def mappings(self):
            return self

    class Db:
        def execute(self, statement, params):
            sql = str(statement)
            if "SELECT r.route_request_id" in sql:
                return Result((ROUTE_ID, "unavailable"))
            assert "WHERE" in sql and assistant_queue._ACTIVE_CLAIM.strip() in sql
            saved.update(params)
            return Result(None)

    @contextmanager
    def transaction():
        yield Db()

    monkeypatch.setattr(assistant_queue, "transaction", transaction)
    monkeypatch.setattr(assistant_queue, "delete_destination", lambda _run_id: None)
    result = AgentResult(
        answer="과거 지하철 통계 기준 2번 경로가 조건부 우위입니다.",
        route_request_id=ROUTE_ID,
        used_tools=[UsedTool(**MARKER)],
    )
    assistant_queue.PostgresAssistantQueue().finish(
        assistant_queue.Claim("run_01M835BMB1QD1DFYQEN3GR8FVK", 1, 10), result,
    )
    assert saved["answer"] == assistant.ROUTE_CHECK_ANSWER
    assert saved["route_id"] == ROUTE_ID
    assert saved["evidence"] == "[]"
    assert json.loads(saved["tools"]) == [{
        "tool": "request_return_route", "ok": True, "error_code": None,
        "route_request_id": ROUTE_ID, "completion_kind": "kakao_sync_valid",
    }]
    assert "과거 지하철" not in json.dumps(saved, ensure_ascii=False)
