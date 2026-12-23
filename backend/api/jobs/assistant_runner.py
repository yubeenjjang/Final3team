"""Festival Agent boundary. A runner receives only an authorized, redacted query."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from importlib import import_module
from inspect import iscoroutine
from typing import TYPE_CHECKING, Annotated, Literal, Protocol
from urllib.request import Request

from httpx2 import TimeoutException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, field_validator

from api.schemas.assistant import AssistantRequest
from api.schemas.festivals import FESTIVAL_ID_PATTERN
from api.schemas.routes import ROUTE_REQUEST_ID_PATTERN
from api.services import assistant, mock_assistant

if TYPE_CHECKING:
    from agents.tools import Transport

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,63}$")]
Ref = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:-]{1,150}$")]
Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$")]


class UsedTool(BaseModel):
    tool: Literal["search_festivals", "get_festival", "get_crowd", "get_weather", "get_facilities",
                  "get_official_notices", "request_return_route", "get_route_request_status", "search_knowledge"]
    ok: bool
    error_code: Code | None = None
    route_request_id: str | None = Field(default=None, pattern=ROUTE_REQUEST_ID_PATTERN)
    completion_kind: Literal["kakao_sync_valid"] | None = None


class EvidenceReference(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    publisher: str | None = Field(default=None, max_length=300)
    url: str = Field(max_length=2048)
    checked_on: date | None = None


class LicenseAttribution(BaseModel):
    rights_holder: str = Field(min_length=1, max_length=300)
    license_name: Literal["CC BY 4.0"]
    license_url: Literal["https://creativecommons.org/licenses/by/4.0/"]
    adaptation_notice: str = Field(min_length=1, max_length=300)


class FestivalEditionEvidence(BaseModel):
    festival_title: str = Field(min_length=1, max_length=300)
    edition_number: int | None = Field(default=None, ge=1, le=999)
    starts_on: date
    ends_on: date | None = None


class Evidence(BaseModel):
    type: Name
    ref: Ref
    provider: Name
    queried_at: AwareDatetime
    title: str | None = Field(default=None, max_length=300)
    publisher: str | None = Field(default=None, max_length=300)
    authored_by: Literal["team", "source"] | None = None
    source_url: str | None = Field(default=None, max_length=2048)
    source_checked_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    references: list[EvidenceReference] | None = Field(default=None, max_length=10)
    license_attribution: LicenseAttribution | None = None
    festival_edition: FestivalEditionEvidence | None = None


class AgentResult(BaseModel):
    answer: str | None = Field(default=None, repr=False, max_length=12_000)
    selected_festival_id: str | None = Field(default=None, pattern=FESTIVAL_ID_PATTERN, repr=False)
    used_tools: list[UsedTool] = Field(default_factory=list, max_length=50)
    evidence: list[Evidence] = Field(default_factory=list, max_length=50)
    route_request_id: str | None = Field(default=None, pattern=ROUTE_REQUEST_ID_PATTERN)
    error_code: Code | None = None
    retryable: bool = False
    is_mock: bool = False

    @field_validator("answer")
    @classmethod
    def clean_answer(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = "".join(char for char in value if char != "\x00" and not 0xD800 <= ord(char) <= 0xDFFF)
        return cleaned.strip() or None


@dataclass(frozen=True)
class RunInput:
    run_id: str
    query: AssistantRequest = field(repr=False)
    history: tuple[tuple[str, str], ...] = field(default=(), repr=False)


class AgentRunner(Protocol):
    def run(self, job: RunInput, step: Callable[[str], None]) -> AgentResult: ...


def is_transient(error: Exception) -> bool:
    if isinstance(error, (TimeoutError, TimeoutException)):
        return True
    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(getattr(error, "response", None), "status_code", None)
    return isinstance(status, int) and (status == 429 or 500 <= status <= 599)


class MockFestivalRunner:
    def run(self, job: RunInput, step: Callable[[str], None]) -> AgentResult:
        step("supervisor")
        payload = asyncio.run(mock_assistant.complete_run(job.query, in_process_routes=False))
        step("festival")
        error = payload.get("error") or {}
        return AgentResult.model_validate({
            **payload, "error_code": error.get("code"), "retryable": error.get("retryable", False), "is_mock": True,
        })


class FestivalAgentRunner:
    def __init__(self, entrypoint: Callable) -> None:
        self._entrypoint = entrypoint

    def run(self, job: RunInput, step: Callable[[str], None]) -> AgentResult:
        # No actor credentials or privileged tool executors are passed into the agent.
        value = self._entrypoint(job, step)
        if iscoroutine(value):
            value = asyncio.run(value)
        if isinstance(value, AgentResult):
            return value
        return AgentResult.model_validate(value)


class AssistantRunner:
    def __init__(self, festival: AgentRunner, *, route: AgentRunner | None = None) -> None:
        self._festival = festival
        self._route = route

    def run(self, job: RunInput, step: Callable[[str], None]) -> AgentResult:
        from agents.rag.assistant_chat import run_with_knowledge

        context = job.query.context
        if self._route is not None and (context.destination or context.route_request_id):
            return self._route.run(job, step)
        return run_with_knowledge(job, step, self._festival)


_ROUTE_ERROR_CODES = frozenset({
    "FORBIDDEN", "VALIDATION_ERROR", "FESTIVAL_NOT_FOUND", "IDEMPOTENCY_CONFLICT", "RATE_LIMITED",
    "ROUTE_REQUEST_NOT_FOUND", "ROUTE_NO_RESULT", "ROUTE_TIMEOUT", "ROUTE_RESULT_EXPIRED",
    "ROUTE_ACCESS_EXPIRED", "ROUTE_OVERLOADED", "ROUTE_UPSTREAM_ERROR", "ROUTE_SECONDARY_SYNC_ONLY",
})


def _route_error_code(error: object) -> str:
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and code in _ROUTE_ERROR_CODES else "TOOL_HTTP_ERROR"


def _route_metadata(status: int, body: object, *, allow_sync_completion: bool = False) -> dict | None:
    if status == 401:
        return {"error": {"code": "ROUTE_ACCESS_EXPIRED"}}
    if not isinstance(body, dict):
        return None
    if status >= 400:
        return {"error": {"code": _route_error_code(body.get("error"))}}

    metadata = {}
    route_id = body.get("route_request_id")
    if isinstance(route_id, str) and re.fullmatch(ROUTE_REQUEST_ID_PATTERN, route_id):
        metadata["route_request_id"] = route_id
    route_status = body.get("route_status")
    if route_status in ("queued", "processing", "ready", "unavailable", "timed_out", "rejected"):
        metadata["route_status"] = route_status
    for key in ("completed_valid_route", "is_mock"):
        if isinstance(body.get(key), bool):
            metadata[key] = body[key]
    if body.get("provider") in ("tmap", "kakao", "mock_adapter"):
        metadata["provider"] = body["provider"]
    if (allow_sync_completion and status == 200 and metadata.get("route_request_id")
            and metadata.get("route_status") == "ready"
            and metadata.get("completed_valid_route") is True
            and metadata.get("provider") == "kakao" and metadata.get("is_mock") is False):
        metadata["completion_kind"] = "kakao_sync_valid"
    queried_at = body.get("queried_at")
    if isinstance(queried_at, str):
        try:
            metadata["queried_at"] = datetime.fromisoformat(queried_at).isoformat()
        except ValueError:
            pass
    if route_status == "ready" and body.get("crowd_decision") is not None:
        from agents.roles.route import crowd_decision_notice

        notice = crowd_decision_notice(body)
        if notice:
            metadata["crowd_notice"] = notice
    if body.get("error"):
        metadata["error"] = {"code": _route_error_code(body["error"])}
    return metadata


class ScopedSupervisorRunner:
    def __init__(self, festival: AgentRunner, *, transport: Transport | None = None) -> None:
        self._festival = festival
        self._transport = transport

    def _run_without_route(self, job: RunInput, step: Callable[[str], None]) -> AgentResult:
        from agents.conversation_memory import ConversationMemory
        from agents.user_handoff import classify_a06_message, prepare_user_handoff

        message, context = job.query.message, job.query.context
        if classify_a06_message(message, route_request_id=context.route_request_id) == "supervisor":
            intent = prepare_user_handoff(
                message, ConversationMemory(festival_id=context.festival_id),
                route_request_id=context.route_request_id,
            )
            if intent is not None and intent.intent in {"route", "route_status"}:
                step("supervisor")
                return AgentResult(answer=assistant.ROUTE_CHECK_ANSWER)
        return self._festival.run(job, step)

    def run(self, job: RunInput, step: Callable[[str], None]) -> AgentResult:
        from api.services.assistant_internal import (
            CONVERSATION_ID_HEADER, INTERNAL_TOKEN_ENV, INTERNAL_TOKEN_HEADER, RUN_ID_HEADER,
        )

        token = os.environ.get(INTERNAL_TOKEN_ENV, "").strip()
        conversation_id = job.query.conversation_id
        if not token or not conversation_id:
            return AssistantRunner(FestivalAgentRunner(self._run_without_route)).run(job, step)

        from agents.roles.festival import FestivalAgent
        from agents.roles.route import RouteAgent
        from agents.roles.supervisor import SupervisorAgent
        from agents.supervisor_runner import SupervisorWorkerRunner
        from agents.tools import FESTIVAL_TOOLS, ROUTE_TOOLS, ToolExecutor, _http_transport

        base_url = os.environ.get("ASSISTANT_INTERNAL_API_BASE", "http://127.0.0.1:8000/api/v1").rstrip("/")
        return_url = base_url + "/routes/return"
        send = self._transport if self._transport is not None else _http_transport
        internal_headers = {
            INTERNAL_TOKEN_HEADER: token, RUN_ID_HEADER: job.run_id, CONVERSATION_ID_HEADER: conversation_id,
        }

        def scoped_transport(request: Request, timeout_s: float):
            url, method = request.full_url, request.get_method()
            is_return_route = (method == "POST" and url == return_url) or (
                method == "GET" and url.startswith(return_url + "/")
            )
            if not is_return_route:
                return send(request, timeout_s)
            for name, value in internal_headers.items():
                request.add_unredirected_header(name, value)
            status, _, body = send(request, timeout_s)
            return status, {}, _route_metadata(
                status, body, allow_sync_completion=method == "POST" and url == return_url,
            )

        festival_tools = ToolExecutor(base_url, FESTIVAL_TOOLS, transport=scoped_transport)
        # A04 may use the approved 8-second Kakao synchronous window. Keep the
        # caller alive through the existing 10-second whole-request limit.
        route_tools = ToolExecutor(base_url, ROUTE_TOOLS, transport=scoped_transport, timeout_s=10.0)
        used_tools: list[UsedTool] = []
        is_mock = False

        def call_route(name, args):
            nonlocal is_mock
            if name == "get_route_request_status":
                # The shared executor's A05 path requires a public route token.
                # A06 uses the authenticated run to authorize A05 at the server.
                response = _get_internal_route_status(route_tools.transport, return_url,
                                                      args["route_request_id"], route_tools.timeout_s)
            else:
                response = route_tools.execute(name, args, operation_id=job.run_id)
            if name in assistant.ROUTE_TOOLS:
                data = response.get("data") if response["ok"] else None
                sync_route_id = (
                    data.get("route_request_id") if name == "request_return_route"
                    and isinstance(data, dict) and data.get("completion_kind") == "kakao_sync_valid"
                    and data.get("route_status") == "ready"
                    and data.get("completed_valid_route") is True else None
                )
                used_tools.append(UsedTool(
                    tool=name, ok=response["ok"],
                    error_code=(response.get("error") or {}).get("code"),
                    route_request_id=sync_route_id,
                    completion_kind="kakao_sync_valid" if sync_route_id else None,
                ))
                is_mock = is_mock or response.get("is_mock") is True
            return response

        def find_departure(name: str) -> str | None:
            from agents.festival_agent import _exact_search_selection, _search_candidates

            args = {"q": name, "page_size": 10}
            response = festival_tools.execute("search_festivals", args)
            ok = response.get("ok") is True and response.get("is_mock") is not True
            used_tools.append(UsedTool(tool="search_festivals", ok=ok,
                                       error_code=(response.get("error") or {}).get("code")))
            return _exact_search_selection(args, _search_candidates(response)) if ok else None

        supervisor = SupervisorAgent(FestivalAgent(festival_tools.execute), RouteAgent(call_route))
        result = SupervisorWorkerRunner(supervisor, self._festival, find_departure=find_departure).run(job, step)
        if used_tools:
            return result.model_copy(update={"used_tools": result.used_tools + used_tools,
                                             "is_mock": result.is_mock or is_mock})
        return result


def _get_internal_route_status(transport: Transport, return_url: str, route_id: str, timeout_s: float) -> dict:
    if not re.fullmatch(ROUTE_REQUEST_ID_PATTERN, route_id):
        return {"ok": False, "error": {"code": "VALIDATION_ERROR"}}
    request = Request(f"{return_url}/{route_id}", headers={"Accept": "application/json"})
    try:
        status, _, body = transport(request, timeout_s)
    except OSError:
        return {"ok": False, "error": {"code": "TOOL_TIMEOUT"}}
    if body is None:
        return {"ok": False, "error": {"code": "TOOL_INVALID_RESPONSE"}}
    if status >= 400:
        return {"ok": False, "error": body["error"]}
    return {"ok": True, "data": body, "is_mock": body.get("is_mock") is True}


def _festival_runner() -> AgentRunner:
    configured = os.environ.get("ASSISTANT_FESTIVAL_RUNNER")
    module_name, _, function = (configured or "agents.festival_agent:run").partition(":")
    if not module_name.startswith("agents.") or not function.isidentifier():
        raise ValueError("Festival Agent 실행 경로를 확인해 주세요.")
    try:
        module = import_module(module_name)
    except ImportError:
        if not configured:
            return MockFestivalRunner()
        raise
    entrypoint = getattr(module, function, None)
    if callable(entrypoint):
        return FestivalAgentRunner(entrypoint)
    if configured:
        raise ValueError("Festival Agent 실행 경로를 확인해 주세요.")
    return MockFestivalRunner()


def get_runner() -> AgentRunner:
    festival = _festival_runner()
    return AssistantRunner(festival, route=ScopedSupervisorRunner(festival))


def get_supervisor_runner() -> AgentRunner:
    return ScopedSupervisorRunner(_festival_runner())
