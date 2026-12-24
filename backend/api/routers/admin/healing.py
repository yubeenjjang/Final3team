"""A15·A16·A18·A19 운영자 장애 대응 API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from api.deps import CurrentUser, require_role
from api.schemas.healing import (
    INCIDENT_PATTERN, AllowedActions, IncidentDetail, IncidentPage, IncidentQuery, MetricsQuery, MetricsResult, PlanReceipt,
    RecoveryPlanInput,
)
from api.services import healing, host_metrics, site_metrics

router = APIRouter(prefix="/admin")
Operator = Annotated[CurrentUser, Depends(require_role("operator", "admin"))]
IncidentPath = Annotated[str, Path(pattern=INCIDENT_PATTERN)]


@router.get("/incidents")
def list_incidents(query: Annotated[IncidentQuery, Query()], _: Operator) -> IncidentPage:
    return healing.list_incidents(query)


@router.get("/incidents/{incident_id}")
def incident_detail(incident_id: IncidentPath, _: Operator) -> IncidentDetail:
    return healing.incident_detail(incident_id)


@router.get("/route-metrics")
async def route_metrics(
    query: Annotated[MetricsQuery, Query()], _: Operator, request: Request,
) -> MetricsResult | site_metrics.SiteMetricsResult | host_metrics.HostMetricsResult:
    if query.scope == "host":
        return await host_metrics.read(query.from_at, query.to_at)
    if query.scope == "site":
        collector = getattr(request.app.state, "site_metrics", None)
        return await site_metrics.read(collector, query.window, query.from_at, query.to_at)
    return await run_in_threadpool(healing.route_metrics, query)


@router.get("/incidents/{incident_id}/allowed-actions")
def allowed_actions(incident_id: IncidentPath, _: Operator) -> AllowedActions:
    return healing.healing_service.allowed_actions(incident_id)


@router.post("/incidents/{incident_id}/recovery-plans", status_code=202, responses={201: {"model": PlanReceipt}})
def submit_plan(
    incident_id: IncidentPath, payload: RecoveryPlanInput, operator: Operator, request: Request, response: Response,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> PlanReceipt:
    receipt = healing.healing_service.submit_plan(
        incident_id, payload, idempotency_key=idempotency_key,
        submitted_by=operator.claims.user_id, request_id=request.state.request_id,
    )
    response.status_code = 202 if receipt["attempt_id"] else 201
    return PlanReceipt.model_validate(receipt)
