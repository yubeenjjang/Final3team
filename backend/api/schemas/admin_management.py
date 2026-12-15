from datetime import datetime
from typing import Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, Field

Item = TypeVar("Item")
MemberStatus = Literal["active", "disabled", "deleted"]
CompanionStatus = Literal["open", "full", "ended", "cancelled"]
ActivityKind = Literal["festival", "report", "chat_access", "rag_document", "notice"]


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
