import secrets
import string
from datetime import datetime

from starlette.concurrency import run_in_threadpool

from api.errors import ApiError
from api.mocks.store import (
    AssistantRun,
    assistant_conversations,
    assistant_lock,
    assistant_request_keys,
    assistant_runs,
)
from api.routers.festivals.catalog import uses_festival_db
from api.schemas.assistant import AssistantRequest
from api.schemas.festivals import FestivalQuery
from api.schemas.routes import PlaceEndpoint
from api.services import assistant, assistant_destination, festival_store, real_routes
from api.services.festival_lookup import find_festival
from api.services.mock_routes import create_ready_route
from ulid import ULID

_ALPHABET = string.ascii_letters + string.digits
_MOCK_FESTIVAL_ID = "fst_000001"


def _now() -> str:
    return assistant.now().astimezone(assistant.KST).isoformat()


def _unique_id(prefix: str, existing: set[str] | dict[str, AssistantRun]) -> str:
    while True:
        candidate = prefix + str(ULID())
        if candidate not in existing:
            return candidate


def _verify_route_context(route_id: str, conversation_id: str | None, access: assistant.RunAccess) -> None:
    from api.services.assistant_internal import memory_return_binding

    service = real_routes.get_service() if real_routes.uses_real_routes() else None
    if service is not None and service._store is not None:
        binding = service._store.assistant_route_binding(route_id)
        if binding is None:
            raise assistant.forbidden()
        origin_id, token_hash, submitted_at = (
            binding["run_id"], binding["access_token_hash"], binding["submitted_at"],
        )
    else:
        binding = memory_return_binding(route_id, service)
        if binding is None:
            raise assistant.forbidden()
        origin_id, token_hash, submitted_at = (
            binding.run_id, assistant.digest(binding.access_token), binding.submitted_at,
        )
    origin = assistant_runs.get(origin_id) if origin_id else None
    owned = origin is not None and assistant.owns_route_origin(
        conversation_id, origin.conversation_id, origin.user_id, origin.anonymous_session_hash, access,
    )
    assistant.authorize_route_context(owned, token_hash, submitted_at, access)


def create_run(
    request: AssistantRequest, body: object, access: assistant.RunAccess,
) -> dict[str, object]:
    submitted_body = assistant.digest(assistant.canonical_body(body))
    with assistant_lock:
        existing_id = assistant_request_keys.get(request.request_id)
        if existing_id is not None:
            existing = assistant_runs[existing_id]
            assistant.authorize_replay(
                existing.user_id, existing.anonymous_session_hash, assistant.digest(existing.access_token),
                datetime.fromisoformat(existing.queued_at), access,
            )
            if existing.body != submitted_body:
                raise assistant.conflict()
            # Keep the mock submission response stable for the demonstration.
            return _accepted(existing)

        conversation_id = request.conversation_id
        if conversation_id is not None:
            for previous in assistant_runs.values():
                if previous.conversation_id != conversation_id:
                    continue
                if access.user_id is not None and previous.user_id == access.user_id:
                    break
                if access.user_id is None and previous.user_id is None and assistant.matches(
                    assistant.digest(previous.access_token), access.token_hash,
                ):
                    assistant.authorize_run(None, assistant.digest(previous.access_token),
                                            datetime.fromisoformat(previous.queued_at), access)
                    break
            else:
                raise assistant.forbidden()
        if request.context.route_request_id is not None:
            _verify_route_context(request.context.route_request_id, conversation_id, access)
        new_conversation = conversation_id is None
        if new_conversation:
            conversation_id = _unique_id("cv_", assistant_conversations)

        run_id = _unique_id("run_", assistant_runs)
        destination = request.context.destination
        record = AssistantRun(
            run_id=run_id,
            conversation_id=conversation_id,
            access_token="rat_" + "".join(secrets.choice(_ALPHABET) for _ in range(24)),
            request=request.model_copy(update={
                "message": assistant.mask_private_text(request.message),
                "conversation_id": conversation_id,
                "context": request.context.model_copy(update={"destination": None}),
            }),
            body=submitted_body,
            queued_at=_now(),
            user_id=access.user_id,
            anonymous_session_hash=access.session_hash,
        )
        if destination is not None:
            assistant_destination.save_destination(run_id, destination)
        if new_conversation:
            assistant_conversations.add(conversation_id)
        assistant_request_keys[request.request_id] = run_id
        assistant_runs[run_id] = record
        return _accepted(record)


def _accepted(run: AssistantRun) -> dict[str, object]:
    return assistant.accepted(
        run.run_id, run.conversation_id, "queued", run.access_token,
        not assistant.uses_assistant_openai(),
    )


def _run_real_assistant(
    run_id: str, request: AssistantRequest, history: tuple[tuple[str, str], ...],
) -> dict[str, object]:
    # Import lazily: assistant_runner imports this module for its mock fallback.
    from api.jobs.assistant_runner import AgentResult, RunInput, get_runner, is_transient

    try:
        result = get_runner().run(RunInput(run_id, request, history), lambda _: None)
    except Exception as error:
        result = AgentResult(error_code=assistant.FAILURE_CODE, retryable=is_transient(error))
    error_code = result.error_code or (None if result.answer else assistant.FAILURE_CODE)
    if error_code:
        return {
            "run_status": "failed",
            "error": assistant.failure(error_code, result.retryable),
            "used_tools": [tool.model_dump() for tool in result.used_tools],
            "evidence": [],
            "is_mock": result.is_mock,
        }
    return {
        "run_status": "succeeded",
        "answer": result.answer,
        "used_tools": [tool.model_dump() for tool in result.used_tools],
        "evidence": [item.model_dump(mode="json") for item in result.evidence],
        "route_request_id": result.route_request_id,
        "selected_festival_id": result.selected_festival_id if not result.is_mock else None,
        "is_mock": result.is_mock,
    }


async def get_run(run_id: str, access: assistant.RunAccess) -> dict[str, object]:
    from api.services.assistant_internal import registered_return_id, return_route_status

    assistant.require_access(access)
    with assistant_lock:
        run = assistant_runs.get(run_id)
        if run is None:
            raise assistant.not_found()
    async with run.progress_lock:
        assistant.authorize_run(run.user_id, assistant.digest(run.access_token), datetime.fromisoformat(run.queued_at), access)
        registered_id = await run_in_threadpool(registered_return_id, run_id)
        approved_id = registered_id or run.request.context.route_request_id
        if run.started_at is None:
            run.started_at = _now()
        elif run.outcome is None:
            destination = await run_in_threadpool(assistant_destination.load_destination, run.run_id)
            request = run.request.model_copy(update={
                "context": run.request.context.model_copy(update={
                    "destination": destination, "route_request_id": approved_id,
                }),
            })
            history = ()
            if assistant.uses_assistant_openai():
                with assistant_lock:
                    earlier = [item for item in assistant_runs.values()
                               if item.conversation_id == run.conversation_id
                               and (item.queued_at, item.run_id) < (run.queued_at, run.run_id)
                               and (item.outcome or {}).get("run_status") == "succeeded"]
                earlier = sorted(earlier, key=lambda item: (item.queued_at, item.run_id))[-8:]
                history = tuple((item.request.message, assistant.mask_private_text(item.outcome["answer"]))
                                for item in earlier if item.outcome and isinstance(item.outcome.get("answer"), str))
                if not request.context.festival_id:
                    for item in reversed(earlier):
                        outcome = item.outcome or {}
                        selected = outcome.get("selected_festival_id") or item.request.context.festival_id
                        if selected:
                            request.context.festival_id = selected
                            break
            try:
                run.outcome = (
                    await run_in_threadpool(_run_real_assistant, run.run_id, request, history)
                    if assistant.uses_assistant_openai()
                    else await complete_run(request, run_id=run.run_id)
                )
                run.ended_at = _now()
            finally:
                await run_in_threadpool(assistant_destination.delete_destination, run.run_id)
            if assistant.uses_assistant_openai():
                registered_id = await run_in_threadpool(registered_return_id, run_id)
                approved_id = registered_id or approved_id
        result = {
            "run_id": run.run_id,
            "conversation_id": run.conversation_id,
            "run_status": "running",
            "run_kind": "chat",
            "answer": None,
            "used_tools": [],
            "evidence": [],
            "result": None,
            "error": None,
            "queued_at": run.queued_at,
            "started_at": run.started_at,
            "ended_at": run.ended_at,
            "is_mock": not assistant.uses_assistant_openai(),
            **{key: value for key, value in (run.outcome or {}).items() if key != "selected_festival_id"},
        }
        route_id = approved_id or (result.get("route_request_id") if not assistant.uses_assistant_openai() else None)
        route, token, festival_id = await run_in_threadpool(
            return_route_status, route_id, result["used_tools"],
            allow_sync_completion=result["run_status"] == "succeeded",
        )
        result["answer"] = assistant.route_answer(
            result["answer"], route, registered_id or result.get("route_request_id"), result["used_tools"],
        )
        return {**result, "route_request_id": route_id, "route_access_token": token, "route": route,
                "route_festival_id": festival_id}


def _failed(tool_error: str) -> dict[str, object]:
    return {
        "run_status": "failed",
        "error": assistant.failure(),
        "used_tools": [{"tool": "request_return_route", "ok": False, "error_code": tool_error}],
    }


async def complete_run(
    request: AssistantRequest, *, in_process_routes: bool = True, run_id: str | None = None,
) -> dict[str, object]:
    if isinstance(request, assistant_destination.BareStationReturnRequest) and request.context.festival_id is None:
        return {"run_status": "succeeded", "answer": "어느 축제인지 선택해 주세요."}
    if "실패" in request.message:
        return _failed("TOOL_TIMEOUT")
    wants_route = any(keyword in request.message for keyword in ("귀가", "돌아가", "가는 길"))
    if not wants_route and request.context.destination is not None and "목적지" in request.message:
        from agents.conversation_memory import ConversationMemory
        from agents.user_handoff import prepare_user_handoff

        intent = prepare_user_handoff(request.message, ConversationMemory())
        wants_route = intent is not None and intent.intent == "route"
    route_id = request.context.route_request_id
    if wants_route and (route_id or not in_process_routes):
        return {
            "run_status": "succeeded",
            "answer": assistant.ROUTE_ANSWER if route_id else "귀가 화면에서 경로를 요청해 주세요.(모의)",
            "route_request_id": route_id,
        }
    db_mode = uses_festival_db()
    festival_id = request.context.festival_id
    if festival_id is None and db_mode:
        page = await festival_store.list_festivals(FestivalQuery(status="ongoing", page_size=1))
        festival_id = page.items[0].festival_id if page.items else None
    elif not db_mode:
        festival_id = festival_id if wants_route and festival_id else _MOCK_FESTIVAL_ID
    if wants_route and festival_id is not None:
        return await _complete_route_run(festival_id, request.context.destination, run_id=run_id)

    festival = await find_festival(festival_id) if festival_id is not None else None
    answer = "현재 안내할 수 있는 축제가 없어요.(모의)"
    evidence: list[dict[str, str]] = []
    if festival is not None:
        answer = (
            f"안내할 축제는 {festival.name}예요.(모의)" if db_mode
            else f"이번 주 서울에서 열리는 축제는 {festival.name}예요.(모의)"
        )
        evidence.append({
            "type": "festival", "ref": festival.festival_id, "provider": "tourapi", "queried_at": _now()
        })
    return {
        "run_status": "succeeded",
        "answer": answer,
        "used_tools": [{"tool": "search_festivals", "ok": True, "error_code": None}],
        "evidence": evidence,
    }


async def _complete_route_run(
    festival_id: str, destination: PlaceEndpoint | None, *, run_id: str | None,
) -> dict[str, object]:
    try:
        route_id, _ = await create_ready_route(
            festival_id, destination or PlaceEndpoint(query="서울역"), run_id=run_id,
        )
    except ApiError as error:
        # 형식이 맞는 축제 ID도 경로를 만들 수 없는 경우가 있다.
        return _failed(error.code)
    return {
        "run_status": "succeeded",
        "answer": assistant.ROUTE_ANSWER,
        "route_request_id": route_id,
        "evidence": [{"type": "route", "ref": route_id, "provider": "mock_adapter", "queried_at": _now()}],
        "used_tools": [
            {"tool": "get_festival", "ok": True, "error_code": None},
            {"tool": "request_return_route", "ok": True, "error_code": None},
        ],
    }
