import os
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from api.deps import Authorization
from api.healing import metrics as route_metrics
from api.schemas.routes import (
    ROUTE_REQUEST_ID_PATTERN,
    ReturnRouteRequest,
    VisitRouteRequest,
)
from api.services import (
    assistant_destination,
    assistant_internal,
    bus_crowding,
    mock_routes,
    real_routes,
    route_crowding,
    route_rate_limit,
)
from api.services.route_comparison import attach_recommendations
from api.services.mock_routes import create_route, get_route

router = APIRouter()
ReturnLoader = Callable[[], Awaitable[tuple[int, dict[str, object]]]]
ReturnTrialProvider = Callable[[ReturnRouteRequest, ReturnLoader], Awaitable[tuple[int, dict[str, object]]]]
return_trial_provider: ContextVar[ReturnTrialProvider | None] = ContextVar("return_trial_provider", default=None)

RouteId = Annotated[str, Path(pattern=ROUTE_REQUEST_ID_PATTERN)]
RouteToken = Annotated[str | None, Header(alias="X-Route-Access-Token")]
ScenarioHeader = Annotated[str, Header(alias="X-Mock-Scenario")]
InternalToken = Annotated[str | None, Header(alias=assistant_internal.INTERNAL_TOKEN_HEADER)]
AssistantRunId = Annotated[str | None, Header(alias=assistant_internal.RUN_ID_HEADER)]
AssistantConversationId = Annotated[str | None, Header(alias=assistant_internal.CONVERSATION_ID_HEADER)]


def uses_real_route_request(request: Request, *, internal: bool = False) -> bool:
    return real_routes.uses_real_routes() and (internal or not (
        "X-Mock-Scenario" in request.headers
        and os.environ.get("ROUTE_DEMO_SCENARIOS", "false").strip().lower() == "true"
        and os.environ.get("APP_ENV", "").strip().lower() != "prod"
    ))


@router.post("/routes/return", responses={
    200: {"headers": {"X-Route-Access-Token": {
        "description": "동기 완료된 경로의 후보를 선택할 때 A05에 보낼 토큰",
        "schema": {"type": "string"},
    }}},
    202: {"description": "경로 요청 접수"},
})
async def submit_return_route(
    request: Request,
    route: ReturnRouteRequest,
    scenario: ScenarioHeader = "async_ready",
    authorization: Authorization = None,
    internal_token: InternalToken = None,
    assistant_run_id: AssistantRunId = None,
    assistant_conversation_id: AssistantConversationId = None,
) -> JSONResponse:
    internal = await run_in_threadpool(
        assistant_internal.verify_route_caller,
        internal_token,
        assistant_run_id,
        assistant_conversation_id,
    )
    trial_provider = return_trial_provider.get() if os.environ.get("APP_ENV") == "local" and os.environ.get("ROUTE_PROVIDER") == "mock" else None
    if trial_provider is None:
        await run_in_threadpool(route_rate_limit.enforce, request.client.host if request.client else "unknown", authorization)
    run_id = internal.run_id if internal is not None else None
    if run_id is not None:
        request_key = assistant_internal.return_request_key(run_id)
        route = route.model_copy(update={"request_id": request_key})
        submitted_body = route.model_dump(mode="json")
    else:
        submitted_body = await request.json()
    if uses_real_route_request(request, internal=internal is not None):
        service = real_routes.get_service()
        status, body = await service.create_route("return", route, submitted_body, run_id=run_id)
        if body.get("route_status") == "ready" and body.get("score_version") != "crowd-v2":
            body = route_crowding.attach_v2_response(body, None)
        selection_token = service.return_selection_token
    else:
        if trial_provider is None:
            status, body = await create_route("return", route, submitted_body, scenario, run_id=run_id)
        else:
            async def load_trial_route():
                return await create_route("return", route, submitted_body, "sync_ready")
            status, body = await trial_provider(route, load_trial_route)
        selection_token = mock_routes.return_selection_token
    if run_id is not None:
        await run_in_threadpool(assistant_destination.delete_destination, run_id)
    body = await attach_recommendations(body)
    request.state.result_status = body["route_status"]
    request.state.route_request_id = body["route_request_id"]
    headers = {}
    if run_id is None and body["route_status"] == "ready" and body["provider"] != "kakao":
        headers["X-Route-Access-Token"] = await run_in_threadpool(selection_token, body["route_request_id"])
        headers["Cache-Control"] = "private, no-store"
    if run_id is not None:
        headers["Cache-Control"] = "private, no-store"
    route_metrics.outcome(body)
    return JSONResponse(body, status_code=status, headers=headers)


@router.get("/routes/return/{route_request_id}")
async def get_return_route(
    request: Request, response: Response, route_request_id: RouteId, token: RouteToken = None,
    candidate_id: Annotated[str | None, Query(pattern=r"^c[1-9][0-9]*$", max_length=16)] = None,
    internal_token: InternalToken = None,
    assistant_run_id: AssistantRunId = None,
    assistant_conversation_id: AssistantConversationId = None,
) -> dict[str, object]:
    internal = await run_in_threadpool(
        assistant_internal.verify_route_caller,
        internal_token,
        assistant_run_id,
        assistant_conversation_id,
    )
    live_candidates = None
    if uses_real_route_request(request, internal=internal is not None):
        service = real_routes.get_service()
        effective_token = (
            await run_in_threadpool(
                assistant_internal.authorize_return_lookup,
                internal,
                route_request_id,
                token,
                real_service=service,
            )
            if internal is not None else token
        )
        body = await service.get_route_response("return", route_request_id, effective_token)
        if body.get("route_status") == "ready" and body.get("score_version") != "crowd-v2":
            body = route_crowding.attach_v2_response(body, None)
        if candidate_id is not None and body["route_status"] == "ready":
            live_candidates = service.live_candidates_for_selection(route_request_id)
    else:
        effective_token = (
            await run_in_threadpool(
                assistant_internal.authorize_return_lookup,
                internal,
                route_request_id,
                token,
                real_service=None,
            )
            if internal is not None else token
        )
        body = await run_in_threadpool(get_route, "return", route_request_id, effective_token)
    body = await attach_recommendations(body)
    if candidate_id is not None:
        body = await bus_crowding.selected_candidate(body, candidate_id, live_candidates)
        response.headers["Cache-Control"] = "private, no-store"
    request.state.result_status = body["route_status"]
    request.state.route_request_id = body["route_request_id"]
    return body


@router.post("/routes/visit", responses={202: {"description": "경로 요청 접수"}})
async def submit_visit_route(
    request: Request,
    route: VisitRouteRequest,
    scenario: ScenarioHeader = "async_ready",
    authorization: Authorization = None,
) -> JSONResponse:
    await run_in_threadpool(route_rate_limit.enforce, request.client.host if request.client else "unknown", authorization)
    submitted_body = await request.json()
    if uses_real_route_request(request):
        status, body = await real_routes.get_service().create_route("visit", route, submitted_body)
    else:
        status, body = await create_route("visit", route, submitted_body, scenario)
    body = await attach_recommendations(body)
    request.state.result_status = body["route_status"]
    request.state.route_request_id = body["route_request_id"]
    return JSONResponse(body, status_code=status)


@router.get("/routes/visit/{route_request_id}")
async def get_visit_route(
    request: Request, route_request_id: RouteId, token: RouteToken = None,
) -> dict[str, object]:
    if uses_real_route_request(request):
        body = await real_routes.get_service().get_route_response("visit", route_request_id, token)
    else:
        body = await run_in_threadpool(get_route, "visit", route_request_id, token)
    body = await attach_recommendations(body)
    request.state.result_status = body["route_status"]
    request.state.route_request_id = body["route_request_id"]
    return body
