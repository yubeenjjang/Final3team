from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.deps import CurrentUser, require_role
from api.repositories import admin_management as store
from api.schemas import admin_management as schema

router = APIRouter(prefix="/admin")
Admin = Annotated[CurrentUser, Depends(require_role("admin"))]


@router.get("/members")
def members(query: Annotated[schema.MemberQuery, Query()], _: Admin) -> schema.AdminPage[schema.MemberItem]:
    return schema.AdminPage[schema.MemberItem].model_validate(store.members(query))


@router.get("/companions")
def companions(query: Annotated[schema.CompanionQuery, Query()], _: Admin) -> schema.AdminPage[schema.CompanionItem]:
    return schema.AdminPage[schema.CompanionItem].model_validate(store.companions(query))


@router.get("/audit-logs")
def audit_logs(query: Annotated[schema.ActivityQuery, Query()], _: Admin) -> schema.AdminPage[schema.ActivityItem]:
    return schema.AdminPage[schema.ActivityItem].model_validate(store.activity(query))


@router.get("/providers")
def providers(_: Admin) -> schema.ProviderOverview:
    return store.providers()
