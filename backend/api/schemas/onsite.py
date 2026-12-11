from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class GlowResponse(BaseModel):
    festival_id: str
    onsite_available: bool
    server_now_ms: int
    beat_ms: int
    palette: list[str]
    is_mock: bool = False


OnsiteReason = Literal["bingo", "companion", "favorite"]


class OnsiteFestival(BaseModel):
    """A92 진행 중인 내 축제 한 곳. reasons는 왜 떴는지(빙고 진행 중 · 오늘 동행 약속 · 찜)."""
    festival_id: str
    name: str
    reasons: list[OnsiteReason]
    bingo_done: int | None = None
    meet_at: datetime | None = None


class OnsiteFestivals(BaseModel):
    items: list[OnsiteFestival]
