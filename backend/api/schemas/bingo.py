from typing import Literal

from pydantic import BaseModel, Field

BOARD_ID_PATTERN = r"^bgb_[0-9A-Za-z]{6,26}$"
ROOM_ID_PATTERN = r"^crm_[0-9A-Za-z]{6,26}$"


class BingoCreate(BaseModel):
    room_id: str | None = Field(default=None, pattern=ROOM_ID_PATTERN)


class BingoCell(BaseModel):
    no: int
    kind: str
    label: str
    marked: bool
    marked_by_me: bool
    marked_by_name: str | None


class BingoBoard(BaseModel):
    board_id: str
    festival_id: str
    room_id: str | None
    source: Literal["template", "ai"]
    status: Literal["active", "closed"]
    is_owner: bool
    can_reopen: bool   # 내가 오늘(KST) 만든 판. 마무리해도 오늘 안에는 다시 열 수 있다(A112)
    cells: list[BingoCell]
    done: int
    lines: int
    is_mock: bool = False


class BingoCard(BaseModel):
    board_id: str
    festival_id: str
    festival_name: str
    date: str
    done: int
    lines: int
    people: int
    phrase: str
    closed: bool
    is_mock: bool = False


class BingoMine(BaseModel):
    """A91 이 축제에서 내가 볼 수 있는 판. 진행 중인 판 먼저, 그다음 오늘(KST) 만든 판을 최신순으로."""
    boards: list[BingoBoard]
