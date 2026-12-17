from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

Item = TypeVar("Item")
MemberStatus = Literal["active", "disabled", "deleted"]
CompanionStatus = Literal["open", "full", "ended", "cancelled"]
ActivityKind = Literal["festival", "report", "chat_access", "rag_document", "notice", "member"]


class PageQuery(BaseModel):
    page: int = Field(default=1, ge=1, le=2**31 - 1)
    page_size: int = Field(default=20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class MemberQuery(PageQuery):
    q: str | None = Field(default=None, min_length=1, max_length=100)
    status: MemberStatus | None = None


class CompanionQuery(PageQuery):
    q: str | None = Field(default=None, min_length=1, max_length=100)
    status: CompanionStatus | None = None
    hidden: bool | None = None


class ActivityQuery(PageQuery):
    kind: ActivityKind | None = None


class AdminPage(BaseModel, Generic[Item]):
    items: list[Item]
    page: int
    has_next: bool


class MemberItem(BaseModel):
    user_id: UUID
    display_name: str | None
    role: Literal["user", "operator", "admin"]
    status: MemberStatus
    created_at: datetime
    last_login_at: datetime | None


class MemberChange(BaseModel):
    role: Literal["user", "operator", "admin"] | None = None
    status: Literal["active", "disabled"] | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    report_id: str | None = Field(default=None, pattern=r"^rpt_[0-9A-Za-z]{6,26}$")

    @model_validator(mode="after")
    def require_one_change(self):
        if (self.role is None) == (self.status is None):
            raise ValueError("역할 또는 계정 상태 중 하나를 변경해 주세요.")
        if self.report_id and self.status is None:
            raise ValueError("신고는 계정 상태 변경에 연결할 수 있어요.")
        return self


class MemberReport(BaseModel):
    report_id: str
    target_type: str
    status: str
    reason: str
    action: str | None
    created_at: datetime


class MemberEvent(BaseModel):
    event_id: int
    actor_id: UUID
    action: str
    previous_value: str
    new_value: str
    reason: str
    report_id: str | None
    created_at: datetime


class MemberDetail(BaseModel):
    member: MemberItem
    reports: list[MemberReport]
    open_report_count: int
    events: list[MemberEvent]


class CompanionItem(BaseModel):
    post_id: str
    festival_id: str
    festival_name: str
    author_id: UUID
    author_name: str | None
    status: CompanionStatus
    meet_at: datetime
    capacity: int
    approved_count: int
    memo: str | None
    hidden_at: datetime | None
    created_at: datetime


class ActivityItem(BaseModel):
    record_id: str
    kind: ActivityKind
    actor_id: UUID | None
    target: str
    action: str
    reason: str | None
    occurred_at: datetime


class ProviderItem(BaseModel):
    source_id: str
    name: str
    status: str
    is_realtime: bool
    last_success_at: datetime | None


class QuotaItem(BaseModel):
    provider: str
    used: int
    limit: int
    remaining: int


class IngestionIssue(BaseModel):
    stage: str
    code: str


class IngestionItem(BaseModel):
    job_id: str
    source_id: str
    status: str
    started_at: datetime
    ended_at: datetime | None
    scanned: int
    inserted: int
    updated: int
    rejected: int
    issues: list[IngestionIssue]


class ProviderOverview(BaseModel):
    sources: list[ProviderItem]
    quotas: list[QuotaItem]
    unavailable_quota_groups: list[str]
    recent_jobs: list[IngestionItem]
