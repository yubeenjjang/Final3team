"""축제 현장 기능 API.

- A90 응원봉 모드: GET /festivals/{festival_id}/glow
- A86~A89 축제 빙고·오늘의 축제 카드
- A91 현장 모드용 내 빙고판 목록: GET /festivals/{festival_id}/bingo/mine
- A112 마무리 취소: POST /bingo/{board_id}/reopen
- A92 앱 머리 "● 현장" 알약용 진행 중인 내 축제: GET /me/onsite-festivals
"""
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Path, Response
from starlette.concurrency import run_in_threadpool

from api.auth.tokens import unauthorized, uses_auth_db
from api.deps import Authorization, CurrentUser, get_current_user
from api.mocks.store import auth_lock, favorites_by_user
from api.realtime import chat_socket as realtime
from api.repositories.bingo import (
    MemoryBingo, MockBingo, OnsiteCandidate, RawBoard, SqlBingo, kst_date, made_today,
    mock_onsite_candidates, sql_onsite_candidates,
)
from api.routers.festivals.catalog import get_festival
from api.errors import ApiError
from api.schemas.bingo import BOARD_ID_PATTERN, BingoBoard, BingoCard, BingoCell, BingoCreate, BingoMine
from api.schemas.festivals import FESTIVAL_ID_PATTERN, FestivalDetail
from api.schemas.onsite import GlowResponse, OnsiteFestival, OnsiteFestivals
from api.services import bingo_rules, mock_festival_info, onsite_glow, seoul_crowd
from api.services.festival_lookup import find_festival
from api.services.mock_auth import authenticated_access
from shared.db.session import service_db_session

router = APIRouter(tags=["onsite"])
FestivalId = Annotated[str, Path(pattern=FESTIVAL_ID_PATTERN)]
BoardId = Annotated[str, Path(pattern=BOARD_ID_PATTERN)]
CellNo = Annotated[int, Path(ge=0, le=8)]
T = TypeVar("T")
memory = MemoryBingo()


def _demo_festival_ids() -> frozenset[str]:
    """시연용 축제(ONSITE_DEMO_FESTIVAL_IDS, 쉼표 구분). 운영(APP_ENV=prod)에서는 항상 비어 있다."""
    if os.environ.get("APP_ENV", "").strip().lower() == "prod":
        return frozenset()
    return frozenset(i.strip() for i in os.environ.get("ONSITE_DEMO_FESTIVAL_IDS", "").split(",") if i.strip())


def _onsite_now(festival: FestivalDetail) -> bool:
    """현장 기능을 열지: 진행 중인 축제, 또는 운영이 아닐 때 시연용으로 지정한 축제."""
    return festival.event_status == "ongoing" or festival.festival_id in _demo_festival_ids()


@router.get("/festivals/{festival_id}/glow")
async def get_glow(festival_id: FestivalId, response: Response) -> GlowResponse:
    """A90 응원봉 모드: 진행 중 여부, 서버 시각, 박자 길이, 축제 팔레트."""
    festival = await get_festival(festival_id)  # 없으면 404 FESTIVAL_NOT_FOUND
    response.headers["Cache-Control"] = "no-store"  # 시각 동기화 응답은 캐시하면 안 된다
    return GlowResponse(
        festival_id=festival_id,
        onsite_available=_onsite_now(festival),
        server_now_ms=time.time_ns() // 1_000_000,
        beat_ms=onsite_glow.BEAT_MS,
        palette=onsite_glow.palette_for(festival_id),
    )


# ---------------------------------------------------------------- 빙고: 혼잡하면 경쟁형 미션 빼기(A-11)
CALM_LEVELS = frozenset({"여유", "보통"})


async def _crowded(festival_id: str) -> bool:
    """판을 만들 때 쓸 혼잡 판정. 외부 API는 부르지 않는다(실제 모드는 메모리 캐시만).

    '여유'·'보통'이 확인될 때만 False. '약간 붐빔' 이상이거나 모르면(서울 밖, 캐시 없음, 오류) True.
    """
    try:
        if seoul_crowd.uses_real_crowd():
            result = await seoul_crowd.get_service().get_crowd(festival_id, cache_only=True)
        else:
            result = await mock_festival_info.get_crowd(festival_id, None)
    except Exception:
        return True
    return not (result.status == "ok" and result.areas and result.areas[0].congest_level in CALM_LEVELS)


# ---------------------------------------------------------------- 빙고: 로그인 사용자와 저장소 고르기
def _mock_user_id(authorization: str) -> str:
    with auth_lock:
        return authenticated_access(authorization, datetime.now(timezone.utc))[1].user_id


async def _bingo_user(
    user: Annotated[CurrentUser | None, Depends(get_current_user)], authorization: Authorization = None,
) -> UUID | str:
    if not uses_auth_db():
        if authorization is None:
            raise unauthorized()
        return await run_in_threadpool(_mock_user_id, authorization)
    if user is None:
        raise unauthorized()
    return user.claims.user_id


BingoUser = Annotated[UUID | str, Depends(_bingo_user)]


def _run(user_id: UUID | str, operation: Callable[[SqlBingo | MockBingo], T]) -> T:
    if isinstance(user_id, UUID):
        with service_db_session() as db:
            return operation(SqlBingo(db, user_id))
    return operation(memory.session(user_id))


def _view(board: RawBoard, user_id: UUID | str) -> BingoBoard:
    me = str(user_id)
    is_owner = str(board.owner_id) == me
    cells = []
    for no, cell in enumerate(board.cells):
        marked = no in board.marks
        by = board.marks.get(no)
        cells.append(BingoCell(
            no=no, kind=cell["kind"], label=cell["label"], marked=marked,
            marked_by_me=by is not None and str(by) == me,
            marked_by_name=None if by is None else board.names.get(str(by), "동행"),
        ))
    return BingoBoard(
        board_id=board.board_id, festival_id=board.festival_id, room_id=board.room_id, source=board.source,
        status=board.status, is_owner=is_owner, can_reopen=is_owner and made_today(board), cells=cells,
        done=len(board.marks), lines=bingo_rules.completed_lines(set(board.marks)),
    )


# ---------------------------------------------------------------- A86~A89
@router.post("/festivals/{festival_id}/bingo")
async def create_bingo(
    festival_id: FestivalId, user_id: BingoUser, response: Response,
    body: Annotated[BingoCreate | None, Body()] = None,
) -> BingoBoard:
    """A86 판 만들기. 진행 중인 판이 있으면 그 판을 돌려준다(200), 새로 만들면 201."""
    festival = await get_festival(festival_id)
    if not _onsite_now(festival):
        raise ApiError(409, "BINGO_NOT_ONGOING", "빙고는 축제가 진행 중일 때만 시작할 수 있어요.")
    room_id = body.room_id if body else None
    crowded = await _crowded(festival_id)
    board, created = await run_in_threadpool(
        _run, user_id, lambda store: store.create(festival_id, room_id, crowded=crowded))
    response.status_code = 201 if created else 200
    return _view(board, user_id)


@router.get("/festivals/{festival_id}/bingo/mine")
async def my_bingo(festival_id: FestivalId, user_id: BingoUser) -> BingoMine:
    """A91 이 축제에서 내가 볼 수 있는 판(진행 중 먼저, 그다음 오늘 만든 판). 없으면 빈 목록."""
    await get_festival(festival_id)  # 없으면 404 FESTIVAL_NOT_FOUND
    boards = await run_in_threadpool(_run, user_id, lambda store: store.mine(festival_id))
    return BingoMine(boards=[_view(board, user_id) for board in boards])


@router.get("/bingo/{board_id}")
async def get_bingo(board_id: BoardId, user_id: BingoUser) -> BingoBoard:
    """A87 판 조회. 볼 권한이 없으면 404."""
    board = await run_in_threadpool(_run, user_id, lambda store: store.get(board_id))
    return _view(board, user_id)


@router.put("/bingo/{board_id}/cells/{cell_no}")
async def mark_cell(board_id: BoardId, cell_no: CellNo, user_id: BingoUser) -> BingoBoard:
    """A88 칸 체크. 여러 번 보내도 결과가 같다. 동행 판이면 방에 시스템 메시지."""
    result = await run_in_threadpool(_run, user_id, lambda store: store.mark(board_id, cell_no))
    if result.notified_room is not None:
        await realtime.publish(realtime.room_topic(result.notified_room))
    return _view(result.board, user_id)


@router.delete("/bingo/{board_id}/cells/{cell_no}")
async def unmark_cell(board_id: BoardId, cell_no: CellNo, user_id: BingoUser) -> BingoBoard:
    """A88 칸 해제. 가운데 칸은 해제할 수 없다."""
    board = await run_in_threadpool(_run, user_id, lambda store: store.unmark(board_id, cell_no))
    return _view(board, user_id)


@router.post("/bingo/{board_id}/close")
async def close_bingo(board_id: BoardId, user_id: BingoUser) -> BingoBoard:
    """A89 오늘 마무리. 만든 사람만 할 수 있다."""
    board = await run_in_threadpool(_run, user_id, lambda store: store.close(board_id))
    return _view(board, user_id)


@router.post("/bingo/{board_id}/reopen")
async def reopen_bingo(board_id: BoardId, user_id: BingoUser) -> BingoBoard:
    """A112 마무리 취소. 만든 사람이 판을 만든 날(KST)까지만. 체크는 그대로 남아 있다."""
    board = await run_in_threadpool(_run, user_id, lambda store: store.reopen(board_id))
    return _view(board, user_id)


@router.get("/bingo/{board_id}/card")
async def get_card(board_id: BoardId, user_id: BingoUser) -> BingoCard:
    """A89 오늘의 축제 카드. 숫자는 체크 기록에서 계산한다."""
    board = await run_in_threadpool(_run, user_id, lambda store: store.get(board_id))
    festival = await get_festival(board.festival_id)
    done = len(board.marks)
    lines = bingo_rules.completed_lines(set(board.marks))
    people = 1 if board.room_id is None else max(1, len({str(u) for u in board.marks.values() if u is not None}))
    return BingoCard(
        board_id=board.board_id, festival_id=board.festival_id, festival_name=festival.name,
        date=kst_date(board.created_at), done=done, lines=lines, people=people,
        phrase=bingo_rules.card_phrase(lines, done), closed=board.status == "closed",
    )


# ---------------------------------------------------------------- A92
ONSITE_LIMIT = 5


def _candidates(user_id: UUID | str) -> list[OnsiteCandidate]:
    if isinstance(user_id, UUID):
        with service_db_session() as db:
            return sql_onsite_candidates(db, user_id)
    with auth_lock:
        saved = sorted(favorites_by_user.get(user_id, {}).items(), key=lambda item: item[1].sequence, reverse=True)
    return mock_onsite_candidates(memory, user_id, [festival_id for festival_id, _ in saved])


@router.get("/me/onsite-festivals")
async def my_onsite_festivals(user_id: BingoUser, response: Response) -> OnsiteFestivals:
    """A92 진행 중인 내 축제(빙고 진행 중 → 오늘 동행 약속 → 찜 순서, 최대 5곳). 없으면 빈 목록.

    위치(GPS)는 쓰지 않는다. 앱 머리의 "● 현장" 알약이 이 목록으로 보일지 정한다.
    """
    response.headers["Cache-Control"] = "private, no-store"
    items: list[OnsiteFestival] = []
    for candidate in await run_in_threadpool(_candidates, user_id):
        festival = await find_festival(candidate.festival_id)
        if festival is None or not _onsite_now(festival):
            continue
        items.append(OnsiteFestival(
            festival_id=festival.festival_id, name=festival.name, reasons=candidate.reasons,
            bingo_done=candidate.bingo_done, meet_at=candidate.meet_at,
        ))
        if len(items) == ONSITE_LIMIT:
            break
    return OnsiteFestivals(items=items)
