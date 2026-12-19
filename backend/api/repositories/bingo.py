"""축제 빙고 저장소. DB 모드는 noldaga_service 세션에서 권한을 코드로 확인한다(동행 기능과 같은 방식).

mock 모드(AUTH_PROVIDER가 db가 아님)는 혼자 하는 판만 메모리에 저장한다.
"""
import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ulid import ULID

from api.errors import ApiError
from api.services import bingo_rules as rules
from api.services.companion_chat import append_system_message

UserId = UUID | str


MINE_LIMIT = 5   # A91 한 번에 돌려줄 판 수
CANDIDATE_LIMIT = 30   # A92 종류마다 살펴볼 후보 수


@dataclass
class RawBoard:
    board_id: str
    festival_id: str
    owner_id: UserId
    room_id: str | None
    source: str
    status: str
    cells: list[dict]
    created_at: datetime
    marks: dict[int, UserId | None] = field(default_factory=dict)   # 칸 번호 → 체크한 사람
    names: dict[str, str] = field(default_factory=dict)              # 사람 → 표시 이름


@dataclass
class MarkResult:
    board: RawBoard
    notified_room: str | None = None   # 시스템 메시지를 보낸 동행 방(실시간 알림용)


def not_found() -> ApiError:
    return ApiError(404, "BINGO_NOT_FOUND", "빙고판을 찾을 수 없어요.")


def _check_cell(cell_no: int) -> None:
    if cell_no == rules.CENTER:
        raise ApiError(422, "BINGO_CENTER_FIXED", "가운데 칸은 도착하면 자동으로 채워져요.")


def _check_active(board: RawBoard) -> None:
    if board.status != "active":
        raise ApiError(409, "BINGO_CLOSED", "마무리한 빙고판은 바꿀 수 없어요.")


def made_today(board: RawBoard) -> bool:
    """오늘(KST) 만든 판인가. 마무리 취소(A112)는 판을 만든 날까지만 된다."""
    return kst_date(board.created_at) == kst_date(datetime.now(timezone.utc))


def _check_reopen(board: RawBoard, user_id: UserId) -> None:
    if board.owner_id != user_id:
        raise ApiError(403, "BINGO_REOPEN_FORBIDDEN", "빙고판을 만든 사람만 다시 열 수 있어요.")
    if board.status == "closed" and not made_today(board):
        raise ApiError(409, "BINGO_REOPEN_EXPIRED", "빙고판은 만든 날에만 고칠 수 있어요.")


def _reopen_conflict() -> ApiError:
    return ApiError(409, "BINGO_ALREADY_ACTIVE", "이미 새 빙고판을 시작해서 이 판은 다시 열 수 없어요.")


def _new_id() -> str:
    return "bgb_" + str(ULID())


# ---------------------------------------------------------------- DB 모드
class SqlBingo:
    def __init__(self, db: Session, user_id: UUID) -> None:
        self.db = db
        self.user_id = user_id

    def create(self, festival_id: str, room_id: str | None, *, crowded: bool) -> tuple[RawBoard, bool]:
        if room_id is not None:
            self._check_room(festival_id, room_id)
        existing = self._active_board_id(festival_id, room_id)
        if existing is None:
            cells = rules.pick_cells(random.Random(), solo=room_id is None, crowded=crowded)
            existing = self.db.scalar(text("""
                INSERT INTO public.bingo_boards (board_id, festival_id, owner_id, room_id, cells)
                VALUES (:board_id, :festival_id, :owner, :room_id, CAST(:cells AS jsonb))
                ON CONFLICT DO NOTHING RETURNING board_id
            """), {"board_id": _new_id(), "festival_id": festival_id, "owner": self.user_id,
                   "room_id": room_id, "cells": json.dumps(cells, ensure_ascii=False)})
            if existing is not None:
                self.db.execute(text("""
                    INSERT INTO public.bingo_marks (board_id, cell_no) VALUES (:board_id, :center)
                """), {"board_id": existing, "center": rules.CENTER})
                return self._load(existing), True
            existing = self._active_board_id(festival_id, room_id)   # 동시에 만든 판
        assert existing is not None
        return self._load(existing), False

    def get(self, board_id: str) -> RawBoard:
        return self._load(board_id)

    def mine(self, festival_id: str) -> list[RawBoard]:
        # _load와 같은 권한 규칙: 내 판이거나 참여 중(joined)인 동행 방의 판.
        ids = self.db.scalars(text("""
            SELECT b.board_id FROM public.bingo_boards b
            WHERE b.festival_id = :festival_id
              AND (b.status = 'active'
                   OR b.created_at >= (date_trunc('day', now() AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul'))
              AND (b.owner_id = :uid OR (b.room_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM public.chat_members m
                WHERE m.room_id = b.room_id AND m.user_id = :uid AND m.status = 'joined')))
            ORDER BY (b.status = 'active') DESC, b.created_at DESC
            LIMIT :limit
        """), {"festival_id": festival_id, "uid": self.user_id, "limit": MINE_LIMIT}).all()
        return [self._load(board_id) for board_id in ids]

    def mark(self, board_id: str, cell_no: int) -> MarkResult:
        _check_cell(cell_no)
        board = self._load(board_id, lock=True)
        _check_active(board)
        before = rules.completed_lines(set(board.marks))
        inserted = self.db.scalar(text("""
            INSERT INTO public.bingo_marks (board_id, cell_no, marked_by) VALUES (:board_id, :cell_no, :uid)
            ON CONFLICT DO NOTHING RETURNING cell_no
        """), {"board_id": board_id, "cell_no": cell_no, "uid": self.user_id})
        board = self._load(board_id)
        if inserted is None or board.room_id is None or self._recent_marks(board_id) > rules.NOTICES_PER_MINUTE:
            return MarkResult(board)
        name = board.names.get(str(self.user_id)) or "동행"
        sent = self._notify_once(board, rules.mark_notice(name, board.cells[cell_no]["label"]))
        after = rules.completed_lines(set(board.marks))
        if after > before:
            sent = self._notify_once(board, rules.line_notice(after)) or sent
        return MarkResult(board, board.room_id if sent else None)

    def _notify_once(self, board: RawBoard, body: str) -> bool:
        """해제했다가 다시 체크해도 같은 알림을 두 번 보내지 않는다(이 판이 시작된 뒤 같은 문구가 있으면 건너뜀)."""
        assert board.room_id is not None
        already = self.db.scalar(text("""
            SELECT EXISTS (SELECT 1 FROM public.chat_messages
                           WHERE room_id = :room_id AND msg_type = 'system' AND body = :body
                             AND created_at >= :since)
        """), {"room_id": board.room_id, "body": body, "since": board.created_at})
        if already:
            return False
        append_system_message(self.db, board.room_id, body)
        return True

    def unmark(self, board_id: str, cell_no: int) -> RawBoard:
        _check_cell(cell_no)
        board = self._load(board_id, lock=True)
        _check_active(board)
        self.db.execute(text("DELETE FROM public.bingo_marks WHERE board_id = :board_id AND cell_no = :cell_no"),
                        {"board_id": board_id, "cell_no": cell_no})
        return self._load(board_id)

    def close(self, board_id: str) -> RawBoard:
        board = self._load(board_id, lock=True)
        if board.owner_id != self.user_id:
            raise ApiError(403, "BINGO_CLOSE_FORBIDDEN", "빙고판을 만든 사람만 마무리할 수 있어요.")
        if board.status == "active":
            self.db.execute(text("""
                UPDATE public.bingo_boards SET status = 'closed', closed_at = now() WHERE board_id = :board_id
            """), {"board_id": board_id})
        return self._load(board_id)

    def reopen(self, board_id: str) -> RawBoard:
        board = self._load(board_id, lock=True)
        _check_reopen(board, self.user_id)
        if board.status == "closed":
            try:
                self.db.execute(text("""
                    UPDATE public.bingo_boards SET status = 'active', closed_at = NULL WHERE board_id = :board_id
                """), {"board_id": board_id})
            except IntegrityError as error:   # 진행 중인 판은 하나만(uq_bingo_solo·uq_bingo_room)
                raise _reopen_conflict() from error
        return self._load(board_id)

    # -- 내부
    def _check_room(self, festival_id: str, room_id: str) -> None:
        row = self.db.execute(text("""
            SELECT p.festival_id, r.status AS room_status, m.status AS member_status
            FROM public.companion_posts p
            JOIN public.chat_rooms r ON r.room_id = p.room_id
            LEFT JOIN public.chat_members m ON m.room_id = p.room_id AND m.user_id = :uid
            WHERE p.room_id = :room_id
        """), {"room_id": room_id, "uid": self.user_id}).mappings().first()
        if row is None or row["member_status"] != "joined":
            raise ApiError(403, "BINGO_ROOM_FORBIDDEN", "참여 중인 동행 방에서만 같이 할 수 있어요.")
        if row["festival_id"] != festival_id:
            raise ApiError(422, "BINGO_ROOM_FESTIVAL_MISMATCH", "이 축제의 동행 방이 아니에요.")
        if row["room_status"] != "active":
            raise ApiError(409, "BINGO_ROOM_CLOSED", "끝난 동행 방에서는 빙고를 시작할 수 없어요.")

    def _active_board_id(self, festival_id: str, room_id: str | None) -> str | None:
        if room_id is None:
            return self.db.scalar(text("""
                SELECT board_id FROM public.bingo_boards
                WHERE festival_id = :festival_id AND owner_id = :uid AND room_id IS NULL AND status = 'active'
            """), {"festival_id": festival_id, "uid": self.user_id})
        return self.db.scalar(text("""
            SELECT board_id FROM public.bingo_boards
            WHERE festival_id = :festival_id AND room_id = :room_id AND status = 'active'
        """), {"festival_id": festival_id, "room_id": room_id})

    def _recent_marks(self, board_id: str) -> int:
        return self.db.scalar(text("""
            SELECT count(*) FROM public.bingo_marks
            WHERE board_id = :board_id AND marked_by = :uid AND marked_at > now() - interval '1 minute'
        """), {"board_id": board_id, "uid": self.user_id}) or 0

    def _load(self, board_id: str, *, lock: bool = False) -> RawBoard:
        # 본인 판이거나 참여 중(joined)인 동행 방의 판만 보인다. 아니면 있어도 404.
        row = self.db.execute(text(f"""
            SELECT b.board_id, b.festival_id, b.owner_id, b.room_id, b.source, b.status, b.cells, b.created_at
            FROM public.bingo_boards b
            WHERE b.board_id = :board_id AND (
              b.owner_id = :uid OR (b.room_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM public.chat_members m
                WHERE m.room_id = b.room_id AND m.user_id = :uid AND m.status = 'joined')))
            {"FOR UPDATE OF b" if lock else ""}
        """), {"board_id": board_id, "uid": self.user_id}).mappings().first()
        if row is None:
            raise not_found()
        board = RawBoard(row["board_id"], row["festival_id"], row["owner_id"], row["room_id"], row["source"],
                         row["status"], list(row["cells"]), row["created_at"])
        for mark in self.db.execute(text("""
            SELECT k.cell_no, k.marked_by, p.display_name
            FROM public.bingo_marks k LEFT JOIN public.profiles p ON p.user_id = k.marked_by
            WHERE k.board_id = :board_id
        """), {"board_id": board_id}).mappings():
            board.marks[mark["cell_no"]] = mark["marked_by"]
            if mark["marked_by"] is not None:
                board.names[str(mark["marked_by"])] = mark["display_name"] or "동행"
        if str(self.user_id) not in board.names:
            name = self.db.scalar(text("SELECT display_name FROM public.profiles WHERE user_id = :uid"),
                                  {"uid": self.user_id})
            board.names[str(self.user_id)] = name or "동행"
        return board


# ---------------------------------------------------------------- mock 모드
class MemoryBingo:
    """mock 모드 저장소. 혼자 하는 판만 지원한다(동행 방은 DB 모드에만 있다)."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.boards: dict[str, RawBoard] = {}

    def session(self, user_id: str) -> "MockBingo":
        return MockBingo(self, user_id)


class MockBingo:
    def __init__(self, memory: MemoryBingo, user_id: str) -> None:
        self.memory = memory
        self.user_id = user_id

    def create(self, festival_id: str, room_id: str | None, *, crowded: bool) -> tuple[RawBoard, bool]:
        if room_id is not None:
            raise ApiError(422, "BINGO_ROOM_NEEDS_DB", "동행 방 빙고는 DB 모드에서만 쓸 수 있어요.")
        with self.memory.lock:
            for board in self.memory.boards.values():
                if (board.festival_id, board.owner_id, board.room_id, board.status) == (
                        festival_id, self.user_id, None, "active"):
                    return board, False
            board = RawBoard(_new_id(), festival_id, self.user_id, None, "template", "active",
                             rules.pick_cells(random.Random(), solo=True, crowded=crowded),
                             datetime.now(timezone.utc), {rules.CENTER: None}, {self.user_id: "나"})
            self.memory.boards[board.board_id] = board
            return board, True

    def get(self, board_id: str) -> RawBoard:
        board = self.memory.boards.get(board_id)
        if board is None or board.owner_id != self.user_id:
            raise not_found()
        return board

    def mine(self, festival_id: str) -> list[RawBoard]:
        today = kst_date(datetime.now(timezone.utc))
        with self.memory.lock:
            boards = [b for b in self.memory.boards.values()
                      if b.festival_id == festival_id and b.owner_id == self.user_id
                      and (b.status == "active" or kst_date(b.created_at) == today)]
        boards.sort(key=lambda b: (b.status != "active", -b.created_at.timestamp()))
        return boards[:MINE_LIMIT]

    def mark(self, board_id: str, cell_no: int) -> MarkResult:
        _check_cell(cell_no)
        with self.memory.lock:
            board = self.get(board_id)
            _check_active(board)
            board.marks.setdefault(cell_no, self.user_id)
            return MarkResult(board)

    def unmark(self, board_id: str, cell_no: int) -> RawBoard:
        _check_cell(cell_no)
        with self.memory.lock:
            board = self.get(board_id)
            _check_active(board)
            board.marks.pop(cell_no, None)
            return board

    def close(self, board_id: str) -> RawBoard:
        with self.memory.lock:
            board = self.get(board_id)
            board.status = "closed"
            return board

    def reopen(self, board_id: str) -> RawBoard:
        with self.memory.lock:
            board = self.get(board_id)
            _check_reopen(board, self.user_id)
            if board.status == "closed" and any(
                    other.status == "active" and (other.festival_id, other.owner_id) == (
                        board.festival_id, board.owner_id) for other in self.memory.boards.values()):
                raise _reopen_conflict()
            board.status = "active"
            return board


def kst_date(moment: datetime) -> str:
    return (moment.astimezone(timezone(timedelta(hours=9)))).strftime("%Y.%m.%d")


# ---------------------------------------------------------------- A92 진행 중인 내 축제 후보
@dataclass
class OnsiteCandidate:
    festival_id: str
    reasons: list[str] = field(default_factory=list)
    bingo_done: int | None = None
    meet_at: datetime | None = None


def _add(found: dict[str, OnsiteCandidate], festival_id: str, reason: str) -> OnsiteCandidate:
    candidate = found.setdefault(festival_id, OnsiteCandidate(festival_id))
    if reason not in candidate.reasons:
        candidate.reasons.append(reason)
    return candidate


def sql_onsite_candidates(db: Session, user_id: UUID) -> list[OnsiteCandidate]:
    """빙고 진행 중 → 오늘(KST) 동행 약속 → 찜 순서. 진행 중인지는 호출한 쪽이 축제 정보로 거른다."""
    found: dict[str, OnsiteCandidate] = {}
    for row in db.execute(text("""
        SELECT b.festival_id, (SELECT count(*) FROM public.bingo_marks k WHERE k.board_id = b.board_id) AS done
        FROM public.bingo_boards b
        WHERE b.status = 'active' AND (b.owner_id = :uid OR (b.room_id IS NOT NULL AND EXISTS (
          SELECT 1 FROM public.chat_members m
          WHERE m.room_id = b.room_id AND m.user_id = :uid AND m.status = 'joined')))
        ORDER BY b.created_at DESC LIMIT :limit
    """), {"uid": user_id, "limit": CANDIDATE_LIMIT}).mappings():
        candidate = _add(found, row["festival_id"], "bingo")
        candidate.bingo_done = max(candidate.bingo_done or 0, int(row["done"]))
    for row in db.execute(text("""
        SELECT p.festival_id, p.meet_at
        FROM public.companion_posts p
        JOIN public.chat_members m ON m.room_id = p.room_id AND m.user_id = :uid AND m.status = 'joined'
        WHERE p.status IN ('open', 'full')
          AND p.meet_at >= (date_trunc('day', now() AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul')
          AND p.meet_at < (date_trunc('day', now() AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul') + interval '1 day'
        ORDER BY p.meet_at LIMIT :limit
    """), {"uid": user_id, "limit": CANDIDATE_LIMIT}).mappings():
        candidate = _add(found, row["festival_id"], "companion")
        candidate.meet_at = candidate.meet_at or row["meet_at"]
    for festival_id in db.scalars(text("""
        SELECT festival_id FROM public.favorites WHERE user_id = :uid ORDER BY created_at DESC LIMIT :limit
    """), {"uid": user_id, "limit": CANDIDATE_LIMIT}):
        _add(found, festival_id, "favorite")
    return list(found.values())


def mock_onsite_candidates(memory: MemoryBingo, user_id: str, favorite_ids: list[str]) -> list[OnsiteCandidate]:
    """mock 모드: 빙고(메모리)와 찜만. 동행 방은 DB 모드에만 있다."""
    found: dict[str, OnsiteCandidate] = {}
    with memory.lock:
        boards = sorted((b for b in memory.boards.values() if b.owner_id == user_id and b.status == "active"),
                        key=lambda b: b.created_at, reverse=True)
        for board in boards:
            candidate = _add(found, board.festival_id, "bingo")
            candidate.bingo_done = max(candidate.bingo_done or 0, len(board.marks))
    for festival_id in favorite_ids[:CANDIDATE_LIMIT]:
        _add(found, festival_id, "favorite")
    return list(found.values())
