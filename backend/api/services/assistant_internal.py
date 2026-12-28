"""Internal worker authentication and execution ownership verification for A04/A05."""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import text

from api.errors import ApiError
from api.jobs.assistant_queue import TOTAL_SECONDS
from api.mocks.store import assistant_lock, assistant_runs, route_lock, route_requests
from api.repositories.assistant import transaction
from api.repositories.route_store import TOKEN_TTL, token_hash
from api.schemas.assistant import CONVERSATION_ID_PATTERN, RUN_ID_PATTERN
from api.services import assistant

if TYPE_CHECKING:
    from api.services.real_routes import RealRouteService

INTERNAL_TOKEN_ENV = "ASSISTANT_INTERNAL_API_TOKEN"
INTERNAL_TOKEN_HEADER = "X-Assistant-Internal-Token"
RUN_ID_HEADER = "X-Assistant-Run-ID"
CONVERSATION_ID_HEADER = "X-Assistant-Conversation-ID"

_RUN_ID = re.compile(RUN_ID_PATTERN)
_CONVERSATION_ID = re.compile(CONVERSATION_ID_PATTERN)

_ACTIVE_RUN_QUERY = """
    SELECT a.run_id, a.conversation_id, a.run_kind, a.run_status, a.user_id,
           a.run_token_hash, a.queued_at, a.started_at, a.purged_at,
           a.execution_context, u.status AS user_status
      FROM public.assistant_runs AS a
      LEFT JOIN public.users AS u ON u.user_id = a.user_id
     WHERE a.run_id = :run_id
"""


@dataclass(frozen=True)
class InternalRunContext:
    run_id: str
    conversation_id: str
    preauthorized_route_id: str | None = None


@dataclass(frozen=True)
class MemoryRouteBinding:
    run_id: str | None
    submitted_at: datetime
    festival_id: str
    access_token: str = field(repr=False)


def memory_return_binding(
    route_id: str, real_service: RealRouteService | None,
) -> MemoryRouteBinding | None:
    if real_service is not None:
        record = real_service._records.get(route_id)
        if record is not None and record.direction == "return":
            return MemoryRouteBinding(record.run_id, record.depart_at, record.festival_id, record.access_token)
    else:
        with route_lock:
            record = route_requests.get(route_id)
            if record is not None and record.direction == "return":
                return MemoryRouteBinding(record.run_id, record.submitted_at, record.festival.festival_id,
                                          record.access_token)
    return None


def _internal_forbidden(message: str = "내부 챗봇 요청 권한을 확인할 수 없어요.") -> ApiError:
    return ApiError(403, "FORBIDDEN", message)


def _configured_internal_token() -> str:
    return os.environ.get(INTERNAL_TOKEN_ENV, "").strip()


def return_request_key(run_id: str) -> str:
    secret = os.environ.get("ROUTE_KEY_SECRET") or _configured_internal_token()
    return hmac.digest(secret.encode(), f"assistant-return:{run_id}".encode(), "sha256").hex()


def _verify_db_run(run_id: str, conversation_id: str) -> InternalRunContext:
    with transaction() as db:
        row = db.execute(text(_ACTIVE_RUN_QUERY), {"run_id": run_id}).mappings().one_or_none()
    if row is None:
        raise _internal_forbidden()
    if (
        row["purged_at"] is not None
        or row["run_kind"] != "chat"
        or row["run_status"] != "running"
        or row["conversation_id"] != conversation_id
    ):
        raise _internal_forbidden()

    current = assistant.now()
    if row["user_id"] is not None:
        if row["user_status"] != "active":
            raise _internal_forbidden()
    else:
        if not row["run_token_hash"] or current >= row["queued_at"] + assistant.TOKEN_TTL:
            raise _internal_forbidden()

    started_at = row["started_at"]
    if started_at is not None and current > started_at + timedelta(seconds=TOTAL_SECONDS):
        raise _internal_forbidden()

    context = row["execution_context"] or {}
    preauthorized = context.get("route_request_id") if isinstance(context, dict) else None
    return InternalRunContext(
        run_id=row["run_id"],
        conversation_id=row["conversation_id"],
        preauthorized_route_id=preauthorized if isinstance(preauthorized, str) else None,
    )


def _verify_memory_run(run_id: str, conversation_id: str) -> InternalRunContext:
    with assistant_lock:
        run = assistant_runs.get(run_id)
        if run is None:
            raise _internal_forbidden()
        if (
            run.conversation_id != conversation_id
            or run.started_at is None
            or run.ended_at is not None
        ):
            raise _internal_forbidden()
        queued_at = datetime.fromisoformat(run.queued_at)
        started_at = datetime.fromisoformat(run.started_at)
        user_id = run.user_id
        preauthorized = run.request.context.route_request_id
    current = assistant.now()
    if current > started_at + timedelta(seconds=TOTAL_SECONDS):
        raise _internal_forbidden()
    if user_id is None and current >= queued_at + assistant.TOKEN_TTL:
        raise _internal_forbidden()
    return InternalRunContext(
        run_id=run_id,
        conversation_id=conversation_id,
        preauthorized_route_id=preauthorized,
    )


def verify_route_caller(
    internal_token: str | None,
    run_id: str | None,
    conversation_id: str | None,
) -> InternalRunContext | None:
    """Authenticate an internal assistant worker and verify active run ownership.

    Returns ``None`` when no internal assistant headers are present so normal
    external A04/A05 requests proceed unchanged.
    """
    if internal_token is None and run_id is None and conversation_id is None:
        return None
    expected = _configured_internal_token()
    if not expected or not internal_token or not hmac.compare_digest(internal_token, expected):
        raise _internal_forbidden()
    if (
        not run_id
        or not conversation_id
        or not _RUN_ID.fullmatch(run_id)
        or not _CONVERSATION_ID.fullmatch(conversation_id)
    ):
        raise _internal_forbidden()
    if assistant.uses_assistant_db():
        return _verify_db_run(run_id, conversation_id)
    return _verify_memory_run(run_id, conversation_id)


def authorize_return_lookup(
    context: InternalRunContext,
    route_request_id: str,
    explicit_token: str | None,
    *,
    real_service: RealRouteService | None,
) -> str:
    """Verify that an active run may inspect ``route_request_id`` via A05.

    Existing A05 token verification and TTL rules remain intact:
    - If ``explicit_token`` is supplied, it is still passed through A05 checks.
    - Otherwise, the route's token is derived only after verifying that the
      route belongs to ``context.run_id`` or was pre-authorized on the run, and
      existing expiry checks still apply.
    """
    preauthorized = context.preauthorized_route_id == route_request_id

    if real_service is not None and real_service._store is not None:
        row = real_service._store.assistant_route_binding(route_request_id)
        if row is None:
            if preauthorized:
                raise ApiError(404, "ROUTE_REQUEST_NOT_FOUND", "경로 요청을 찾을 수 없어요.")
            raise _internal_forbidden("이 챗봇 실행에서 조회할 수 없는 경로입니다.")
        if row["run_id"] != context.run_id and not preauthorized:
            raise _internal_forbidden("이 챗봇 실행에서 조회할 수 없는 경로입니다.")
        if explicit_token is not None:
            return explicit_token
        if real_service._now() >= row["submitted_at"] + TOKEN_TTL:
            raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰이 만료됐어요. 새로 요청해 주세요.")
        derived = real_service._db_token(route_request_id)
        if not row["access_token_hash"] or not hmac.compare_digest(row["access_token_hash"], token_hash(derived)):
            raise ApiError(403, "FORBIDDEN", "이 경로를 조회할 수 없는 토큰입니다.")
        return derived

    binding = memory_return_binding(route_request_id, real_service)
    if binding is None and preauthorized:
        raise ApiError(404, "ROUTE_REQUEST_NOT_FOUND", "경로 요청을 찾을 수 없어요.")
    if binding is None or (binding.run_id != context.run_id and not preauthorized):
        raise _internal_forbidden("이 챗봇 실행에서 조회할 수 없는 경로입니다.")
    now = real_service._now() if real_service is not None else assistant.now()
    if now >= binding.submitted_at + TOKEN_TTL:
        raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰이 만료됐어요. 새로 요청해 주세요.")
    return binding.access_token if explicit_token is None else explicit_token


def registered_return_id(run_id: str) -> str | None:
    if assistant.uses_assistant_db():
        with transaction() as db:
            return db.scalar(text("""
                SELECT route_request_id FROM public.route_requests
                 WHERE run_id = :run_id AND direction = 'return' AND request_body_hash IS NOT NULL
                 ORDER BY submitted_at, route_request_id LIMIT 1
            """), {"run_id": run_id})

    from api.services import mock_routes, real_routes

    if not _configured_internal_token():
        return None
    key = return_request_key(run_id)
    if real_routes.uses_real_routes():
        route_id = real_routes.get_service().assistant_return_id(key, run_id)
        if route_id is not None:
            return route_id
    return mock_routes.assistant_return_id(key, run_id)


def _read_return_route(route_id: str) -> tuple[dict, str, str | None]:
    from api.services import mock_routes, real_routes

    service = real_routes.get_service() if real_routes.uses_real_routes() else None
    if service is not None and service._store is not None:
        token = service._db_token(route_id)
        try:
            body = service.get_route("return", route_id, token)
        except ApiError as error:
            if error.status != 404:
                raise
        else:
            # The A05 payload can omit the festival, including after Kakao's
            # one-shot result. Use its existing return-request binding.
            row = service._store.assistant_route_binding(route_id)
            return body, token, row["festival_id"] if row is not None else None

    if service is not None:
        binding = memory_return_binding(route_id, service)
        if binding is not None:
            if service._now() >= binding.submitted_at + TOKEN_TTL:
                raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰이 만료됐어요.")
            body = service.get_route("return", route_id, binding.access_token)
            return body, binding.access_token, binding.festival_id

    binding = memory_return_binding(route_id, None)
    if binding is None:
        raise ApiError(404, "ROUTE_REQUEST_NOT_FOUND", "경로 요청을 찾을 수 없어요.")
    if assistant.now() >= binding.submitted_at + TOKEN_TTL:
        raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰이 만료됐어요.")
    return mock_routes.peek_return_route(route_id), binding.access_token, binding.festival_id


def return_route_status(
    route_id: str | None, used_tools: list[dict], *, allow_sync_completion: bool = False,
) -> tuple[dict | None, str | None, str | None]:
    failures = [
        tool["error_code"] for tool in used_tools
        if tool.get("tool") in assistant.ROUTE_TOOLS and not tool.get("ok") and tool.get("error_code")
    ]
    if "FORBIDDEN" in failures:
        return {"status": "forbidden", "code": "FORBIDDEN", "retry_after_s": None}, None, None
    if route_id is None:
        if failures:
            return {"status": "failed", "code": failures[-1], "retry_after_s": None}, None, None
        return None, None, None

    try:
        body, token, festival_id = _read_return_route(route_id)
    except ApiError as error:
        if error.status not in (401, 403, 404):
            raise
        code = "ROUTE_ACCESS_EXPIRED" if error.status == 401 else error.code
        return {"status": "failed", "code": code, "retry_after_s": None}, None, None

    status = body["route_status"]
    if status in ("queued", "processing"):
        return {"status": "pending", "code": None, "retry_after_s": body.get("retry_after_s", 2)}, token, festival_id
    if status == "ready" and body.get("completed_valid_route") is True and any(
        candidate.get("candidate_id") and candidate.get("service_running") is not False
        for candidate in (body.get("route_candidates") or [])
    ):
        from agents.roles.route import crowd_decision_notice

        ready = {"status": "ready", "code": None, "retry_after_s": None}
        if body.get("crowd_status") in {"pending", "ready", "failed"}:
            ready["crowd_status"] = body["crowd_status"]
        notice = crowd_decision_notice(body)
        if notice:
            ready["crowd_notice"] = notice
        return ready, token, festival_id
    fallback = {"timed_out": "ROUTE_TIMEOUT", "rejected": "ROUTE_OVERLOADED"}.get(status, "ROUTE_NO_RESULT")
    code = (body.get("error") or {}).get("code") or fallback
    if (allow_sync_completion and code == "ROUTE_SECONDARY_SYNC_ONLY" and
            any(tool.get("tool") == "request_return_route" and tool.get("ok") is True
                and tool.get("route_request_id") == route_id
                and tool.get("completion_kind") == "kakao_sync_valid" for tool in used_tools)):
        return {"status": "ready", "code": None, "retry_after_s": None,
                "requery_available": False}, None, festival_id
    if code == "ROUTE_SECONDARY_SYNC_ONLY":
        token = None
    return {"status": "failed", "code": code, "retry_after_s": None}, token, festival_id
