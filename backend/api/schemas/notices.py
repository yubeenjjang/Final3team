from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, AwareDatetime, BaseModel, ConfigDict, StringConstraints, model_validator

from api.schemas.festival_info import NoticeDateTime, NoticeTargets, NoticeType, NoticeVerification
from api.schemas.festivals import FESTIVAL_ID_PATTERN

NOTICE_ID_PATTERN = r"^ntc_[0-9A-Za-z]{6,26}$"
FestivalId = Annotated[str, StringConstraints(pattern=FESTIVAL_ID_PATTERN)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
ApprovalStatus = Literal["pending", "approved", "rejected"]


def validate_source_time(
    source_published_at: datetime | None, effective_to: datetime | None, now: datetime,
) -> None:
    if source_published_at is None:
        return
    if source_published_at > now + timedelta(minutes=5):
        raise ValueError("원문 게시 시각은 현재보다 5분 넘게 늦을 수 없습니다.")
    if effective_to is not None and source_published_at > effective_to:
        raise ValueError("원문 게시 시각은 효력 종료보다 늦을 수 없습니다.")


class NoticeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    festival_id: FestivalId | None = None
    type: NoticeType
    title: Title
    content: str
    effective_from: NoticeDateTime
    effective_to: NoticeDateTime
    source_url: AnyHttpUrl
    targets: NoticeTargets | None = None
    source_published_at: NoticeDateTime | None = None

    @model_validator(mode="after")
    def validate_period(self) -> "NoticeCreate":
        if self.effective_from >= self.effective_to:
            raise ValueError("효력 종료는 시작 이후여야 합니다.")
        validate_source_time(self.source_published_at, self.effective_to, datetime.now(UTC))
        return self


class NoticeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    festival_id: FestivalId | None = None
    type: NoticeType | None = None
    title: Title | None = None
    content: str | None = None
    effective_from: NoticeDateTime | None = None
    effective_to: NoticeDateTime | None = None
    source_url: AnyHttpUrl | None = None
    targets: NoticeTargets | None = None
    source_published_at: NoticeDateTime | None = None

    @model_validator(mode="after")
    def validate_fields(self) -> "NoticeUpdate":
        fields = self.model_fields_set
        nullable_fields = {"festival_id", "targets", "source_published_at"}
        if not fields or any(getattr(self, name) is None for name in fields - nullable_fields):
            raise ValueError("수정할 값이 필요합니다.")
        return self


class NoticeEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason | None = None


class NoticeReview(NoticeEnd):
    decision: Literal["approve", "reject"]

    @model_validator(mode="after")
    def validate_rejection(self) -> "NoticeReview":
        if self.decision == "reject" and self.reason is None:
            raise ValueError("반려 사유가 필요합니다.")
        return self


class NoticeResult(BaseModel):
    notice_id: str
    approval_status: ApprovalStatus


class NoticeWriteResult(NoticeResult):
    targets: NoticeTargets
    source_published_at: AwareDatetime | None
    verification: NoticeVerification


class NoticeDecisionResult(NoticeResult):
    control_version: str | None
