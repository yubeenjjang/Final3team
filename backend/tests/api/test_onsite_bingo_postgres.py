"""축제 빙고 DB 시험 (구현안 5절 A-3·A-4·A-7·A-9, A92). 일회용 PostgreSQL에서만 돈다.

동행 방 판은 DB 모드에만 있어서 mock 시험(test_onsite_bingo.py)으로는 확인할 수 없다.
시험 축제는 내일 열리는 축제라 ONSITE_DEMO_FESTIVAL_IDS로 진행 중으로 만든다(1단계 기능).
"""
import json
import random
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import UUID

import pytest
from sqlalchemy import text

from api.repositories.bingo import SqlBingo
from api.services import bingo_rules
from shared.db import session as sessions

from .test_companions import APPLICATIONS, POSTS
from .test_companions_postgres import companion_sample  # noqa: F401
from .test_my_account import register_and_login
from .test_my_account_postgres import postgres_account  # noqa: F401

pytestmark = pytest.mark.db


@pytest.fixture
def bingo_room(client, companion_sample, monkeypatch):
    """방장(owner)과 승인된 동행(member)이 있는 방, 방에 없는 사람(outsider), 방 빙고판."""
    engine, people, post = companion_sample
    (owner, owner_id, _), (member, member_id, _), (outsider, outsider_id, _) = people
    festival_id = _count(engine, "SELECT festival_id FROM public.companion_posts WHERE post_id = :p",
                         p=post["post_id"])
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ONSITE_DEMO_FESTIVAL_IDS", festival_id)

    application = client.post(f"{POSTS}/{post['post_id']}/applications", headers=member).json()["application_id"]
    assert client.post(f"{APPLICATIONS}/{application}/approve", headers=owner).status_code == 200
    created = client.post(f"/api/v1/festivals/{festival_id}/bingo", headers=owner,
                          json={"room_id": post["room_id"]})
    assert created.status_code == 201, created.text
    board = created.json()
    try:
        yield {
            "engine": engine, "festival_id": festival_id, "room_id": post["room_id"], "board": board,
            "owner": (owner, owner_id), "member": (member, member_id), "outsider": (outsider, outsider_id),
        }
    finally:
        with engine.begin() as db:  # 판이 축제·방·사람을 참조하므로 동행 정리보다 먼저 지운다
            db.execute(text("DELETE FROM public.bingo_boards WHERE festival_id = :f"), {"f": festival_id})


def _count(engine, sql: str, **params) -> int:
    with engine.connect() as db:
        return db.scalar(text(sql), params)


def _first_mission(board: dict) -> int:
    return next(cell["no"] for cell in board["cells"] if cell["no"] != bingo_rules.CENTER)


# ---------------------------------------------------------------- A-3 방 권한 + RLS
def test_db_A3_room_board_visible_to_members_only(client, bingo_room):
    board_url = f"/api/v1/bingo/{bingo_room['board']['board_id']}"
    member, outsider = bingo_room["member"], bingo_room["outsider"]

    assert client.get(board_url, headers=member[0]).status_code == 200
    for response in (client.get(board_url, headers=outsider[0]),
                     client.put(f"{board_url}/cells/0", headers=outsider[0]),
                     client.get(f"{board_url}/card", headers=outsider[0])):
        assert response.status_code == 404 and response.json()["error"]["code"] == "BINGO_NOT_FOUND"

    async def visible(raw_id: str) -> tuple[int, int]:
        async with sessions.user_db_session(UUID(raw_id)) as db:
            assert await db.scalar(text("SELECT current_user")) == "noldaga_app"
            boards = await db.scalar(text("SELECT count(*) FROM public.bingo_boards WHERE festival_id = :f"),
                                     {"f": bingo_room["festival_id"]})
            marks = await db.scalar(text("SELECT count(*) FROM public.bingo_marks WHERE board_id = :b"),
                                    {"b": bingo_room["board"]["board_id"]})
            return boards, marks

    assert client.portal.call(visible, member[1]) == (1, 1)    # 가운데 칸 자동 체크 1건
    assert client.portal.call(visible, outsider[1]) == (0, 0)  # RLS가 막는다


# ---------------------------------------------------------------- A-4 같은 칸 동시 체크
def test_db_A4_concurrent_marks_keep_one_row(bingo_room):
    board_id = bingo_room["board"]["board_id"]
    cell = _first_mission(bingo_room["board"])
    start = Barrier(2)

    def mark(raw_id: str) -> None:
        start.wait(10)
        with sessions.service_db_session() as db:
            SqlBingo(db, UUID(raw_id)).mark(board_id, cell)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(mark, bingo_room[who][1]) for who in ("owner", "member")]:
            future.result(timeout=20)

    assert _count(bingo_room["engine"], """
        SELECT count(*) FROM public.bingo_marks WHERE board_id = :b AND cell_no = :c
    """, b=board_id, c=cell) == 1


# ---------------------------------------------------------------- A-7 동행 방 알림은 한 번만
def test_db_A7_room_notice_once_after_unmark_and_remark(client, bingo_room):
    board = bingo_room["board"]
    cell = _first_mission(board)
    url = f"/api/v1/bingo/{board['board_id']}/cells/{cell}"
    member = bingo_room["member"][0]
    label = board["cells"][cell]["label"]
    notices = """
        SELECT count(*) FROM public.chat_messages
        WHERE room_id = :r AND msg_type = 'system' AND body LIKE :label
    """

    assert client.put(url, headers=member).status_code == 200
    assert _count(bingo_room["engine"], notices, r=bingo_room["room_id"], label=f"%{label}%") == 1
    assert client.delete(url, headers=member).status_code == 200
    assert client.put(url, headers=member).status_code == 200
    assert _count(bingo_room["engine"], notices, r=bingo_room["room_id"], label=f"%{label}%") == 1


# ---------------------------------------------------------------- A-9 카드 숫자 = DB에서 센 값
def test_db_A9_card_numbers_match_marks(client, bingo_room):
    board = bingo_room["board"]
    missions = [cell["no"] for cell in board["cells"] if cell["no"] != bingo_rules.CENTER]
    for headers, cell in ((bingo_room["owner"][0], missions[0]), (bingo_room["member"][0], missions[1]),
                          (bingo_room["owner"][0], missions[2])):
        assert client.put(f"/api/v1/bingo/{board['board_id']}/cells/{cell}", headers=headers).status_code == 200

    card = client.get(f"/api/v1/bingo/{board['board_id']}/card", headers=bingo_room["member"][0]).json()
    engine, board_id = bingo_room["engine"], board["board_id"]
    with engine.connect() as db:
        cells = set(db.scalars(text("SELECT cell_no FROM public.bingo_marks WHERE board_id = :b"),
                               {"b": board_id}))
        people = db.scalar(text("""
            SELECT count(DISTINCT marked_by) FROM public.bingo_marks WHERE board_id = :b AND marked_by IS NOT NULL
        """), {"b": board_id})
    assert (card["done"], card["lines"], card["people"]) == (
        len(cells), bingo_rules.completed_lines(cells), people)
    assert (card["done"], card["people"]) == (4, 2)


# ---------------------------------------------------------------- A112 마무리 취소
def test_db_A112_reopen_owner_today_and_single_active(client, bingo_room):
    engine, board = bingo_room["engine"], bingo_room["board"]
    owner, member, outsider = (bingo_room[who][0] for who in ("owner", "member", "outsider"))
    url = f"/api/v1/bingo/{board['board_id']}"
    cell = _first_mission(board)
    code = lambda response: (response.status_code, response.json()["error"]["code"])  # noqa: E731
    client.put(f"{url}/cells/{cell}", headers=member)
    assert client.post(f"{url}/close", headers=owner).json()["can_reopen"] is True

    assert code(client.post(f"{url}/reopen", headers=outsider)) == (404, "BINGO_NOT_FOUND")
    assert client.get(url, headers=member).json()["can_reopen"] is False
    assert code(client.post(f"{url}/reopen", headers=member)) == (403, "BINGO_REOPEN_FORBIDDEN")
    opened = client.post(f"{url}/reopen", headers=owner)
    assert opened.status_code == 200 and (opened.json()["status"], opened.json()["done"]) == ("active", 2)
    assert _count(engine, "SELECT closed_at IS NULL FROM public.bingo_boards WHERE board_id = :b", b=board["board_id"])
    assert client.delete(f"{url}/cells/{cell}", headers=member).json()["done"] == 1

    # 같은 방에서 새 판을 시작했으면 DB 제약이 막고, 예전 판은 마감된 채로 남는다
    client.post(f"{url}/close", headers=owner)
    newer = client.post(f"/api/v1/festivals/{bingo_room['festival_id']}/bingo", headers=owner,
                        json={"room_id": bingo_room["room_id"]})
    assert newer.status_code == 201
    assert code(client.post(f"{url}/reopen", headers=owner)) == (409, "BINGO_ALREADY_ACTIVE")
    assert client.get(url, headers=owner).json()["status"] == "closed"

    client.post(f"/api/v1/bingo/{newer.json()['board_id']}/close", headers=owner)
    with engine.begin() as db:
        db.execute(text("UPDATE public.bingo_boards SET created_at = created_at - interval '1 day' WHERE board_id = :b"),
                   {"b": board["board_id"]})
    assert code(client.post(f"{url}/reopen", headers=owner)) == (409, "BINGO_REOPEN_EXPIRED")


# ---------------------------------------------------------------- A92 진행 중인 내 축제
def test_db_A92_onsite_festivals_order_and_limit(client, bingo_room, monkeypatch):
    engine, festival_id = bingo_room["engine"], bingo_room["festival_id"]
    owner = bingo_room["owner"][0]
    extra = [f"{festival_id}x{i}" for i in range(6)]
    with engine.begin() as db:
        for fid in extra:
            db.execute(text("""
                INSERT INTO public.festivals (festival_id, title, category, region_code, source_class_level2,
                                              review_status, published_at, start_date, end_date)
                SELECT :fid, title, category, region_code, source_class_level2, review_status, published_at,
                       start_date, end_date
                FROM public.festivals WHERE festival_id = :f
            """), {"fid": fid, "f": festival_id})
    try:
        monkeypatch.setenv("ONSITE_DEMO_FESTIVAL_IDS", ",".join([festival_id, *extra]))
        for fid in extra:
            assert client.put(f"/api/v1/me/favorites/{fid}", headers=owner).status_code == 201

        response = client.get("/api/v1/me/onsite-festivals", headers=owner)
        items = response.json()["items"]
        assert response.status_code == 200 and len(items) == 5
        assert items[0]["festival_id"] == festival_id and items[0]["reasons"][0] == "bingo"
        assert all(item["reasons"] == ["favorite"] for item in items[1:])
        assert [item["festival_id"] for item in items[1:]] == extra[::-1][:4]  # 최근 찜 먼저
    finally:
        with engine.begin() as db:
            db.execute(text("DELETE FROM public.favorites WHERE festival_id = ANY(:ids)"), {"ids": extra})
            db.execute(text("DELETE FROM public.festivals WHERE festival_id = ANY(:ids)"), {"ids": extra})


# ---------------------------------------------------------------- 보존: 축제 끝나고 30일 뒤 삭제
def test_db_retention_deletes_boards_30_days_after_festival_end(client, postgres_account):
    from api.jobs import retention

    engine, key, uids = postgres_account
    owner_id = UUID(register_and_login(client, "rt" + key)[1])
    uids.append(owner_id)
    with engine.begin() as db:
        today = db.scalar(text("SELECT CAST(now() AT TIME ZONE 'Asia/Seoul' AS date)"))
    cases = {   # 축제 ID → (종료일, 판 만든 날, 지워져야 하나)
        f"fst_{key}old": (today - timedelta(days=30), today - timedelta(days=31), True),
        f"fst_{key}new": (today - timedelta(days=29), today - timedelta(days=29), False),
        f"fst_{key}demo": (today - timedelta(days=60), today - timedelta(days=1), False),  # 끝난 축제로 시연
    }
    boards = {fid: f"bgb_{key}{i}" for i, fid in enumerate(cases)}
    cells = json.dumps(bingo_rules.pick_cells(random.Random(0), solo=True, crowded=False), ensure_ascii=False)
    try:
        with engine.begin() as db:
            for fid, (end, made, _) in cases.items():
                db.execute(text("""
                    INSERT INTO public.festivals (festival_id, title, category, region_code, source_class_level2,
                                                  review_status, published_at, start_date, end_date)
                    VALUES (:fid, '보존 시험', 'festival', 'SEOUL', 'EV01', 'approved', now(), :end, :end)
                """), {"fid": fid, "end": end})
                db.execute(text("""
                    INSERT INTO public.bingo_boards (board_id, festival_id, owner_id, cells, created_at)
                    VALUES (:b, :fid, :uid, CAST(:cells AS jsonb), CAST(:made AS timestamp) AT TIME ZONE 'Asia/Seoul')
                """), {"b": boards[fid], "fid": fid, "uid": owner_id, "cells": cells, "made": made})
                db.execute(text("INSERT INTO public.bingo_marks (board_id, cell_no, marked_by) VALUES (:b, 0, :uid)"),
                           {"b": boards[fid], "uid": owner_id})

        with engine.begin() as db:
            counts = retention.sweep(db, db.scalar(text("SELECT now()")))
            left = set(db.scalars(text("SELECT festival_id FROM public.bingo_boards WHERE board_id = ANY(:b)"),
                                  {"b": list(boards.values())}))
            marks = db.scalar(text("SELECT count(*) FROM public.bingo_marks WHERE board_id = ANY(:b)"),
                              {"b": list(boards.values())})
        assert counts["bingo_boards"] >= 1
        assert left == {fid for fid, (_, _, gone) in cases.items() if not gone}
        assert marks == len(left)   # 지운 판의 체크 기록도 함께 사라진다
    finally:
        with engine.begin() as db:
            db.execute(text("DELETE FROM public.bingo_boards WHERE board_id = ANY(:b)"), {"b": list(boards.values())})
