from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query

from api.deps import CurrentUser, require_role
from api.repositories import admin_management as store
from api.schemas import admin_management as schema
from api.schemas.companions import POST_ID_PATTERN

router = APIRouter(prefix="/admin")
Admin = Annotated[CurrentUser, Depends(require_role("admin"))]


@router.get("/members")
def members(query: Annotated[schema.MemberQuery, Query()], _: Admin) -> schema.AdminPage[schema.MemberItem]:
    return schema.AdminPage[schema.MemberItem].model_validate(store.members(query))


@router.get("/members/{user_id}")
def member_detail(user_id: UUID, _: Admin) -> schema.MemberDetail:
    return schema.MemberDetail.model_validate(store.member_detail(user_id))


@router.patch("/members/{user_id}")
def change_member(user_id: UUID, change: schema.MemberChange, admin: Admin) -> schema.MemberItem:
    return schema.MemberItem.model_validate(store.change_member(user_id, admin.claims.user_id, change))


@router.get("/companions")
def companions(query: Annotated[schema.CompanionQuery, Query()], _: Admin) -> schema.AdminPage[schema.CompanionItem]:
    return schema.AdminPage[schema.CompanionItem].model_validate(store.companions(query))


@router.get("/companions/{post_id}/reports")
def companion_reports(post_id: Annotated[str, Path(pattern=POST_ID_PATTERN)],
                      query: Annotated[schema.PageQuery, Query()], _: Admin) -> schema.AdminPage[schema.MemberReport]:
    return schema.AdminPage[schema.MemberReport].model_validate(store.companion_reports(post_id, query))


@router.get("/audit-logs")
def audit_logs(query: Annotated[schema.ActivityQuery, Query()], _: Admin) -> schema.AdminPage[schema.ActivityItem]:
    return schema.AdminPage[schema.ActivityItem].model_validate(store.activity(query))


@router.get("/providers")
def providers(_: Admin) -> schema.ProviderOverview:
    return store.providers()
