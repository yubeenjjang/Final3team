"""축제 빙고·오늘의 축제 카드 시험 (구현안 5절 A-1~A-11). mock 모드 + 규칙 함수.

동행 방 판(A-3 방 권한, A-7 시스템 메시지)과 동시 체크(A-4)는 DB 모드라 로컬 Docker로 확인한다.
"""
import itertools
import random
from datetime import timedelta

import pytest

from api.routers.festivals import onsite
from api.services import bingo_rules as rules

from .test_my_account import register_and_login

ONGOING = "fst_000001"
UPCOMING = "fst_000002"


def create(client, headers, festival_id=ONGOING, **body):
    return client.post(f"/api/v1/festivals/{festival_id}/bingo", headers=headers, json=body or None)


@pytest.fixture
def me(client):
    return register_and_login(client, "bingo_me")


# ---------------------------------------------------------------- 규칙
def test_pick_cells_center_and_kinds() -> None:
    for seed in range(50):
        for solo, crowded in itertools.product((True, False), repeat=2):
            cells = rules.pick_cells(random.Random(seed), solo=solo, crowded=crowded)
            assert len(cells) == 9 and cells[rules.CENTER] == rules.CENTER_CELL
            others = [c for i, c in enumerate(cells) if i != rules.CENTER]
            assert len({c["label"] for c in others}) == 8
            kinds = [c["kind"] for c in others]
            assert max(kinds.count(k) for k in set(kinds)) <= rules.MAX_PER_KIND
            if solo:
                assert "함께" not in kinds
            if crowded:  # A-11
                competitive = {m.label for m in rules.MISSIONS if m.competitive}
                assert not competitive & {c["label"] for c in others}


def test_A5_lines() -> None:
    assert rules.completed_lines(set()) == 0
    assert rules.completed_lines({4}) == 0
    for line in rules.LINES:
        assert rules.completed_lines(set(line)) == 1
    assert rules.completed_lines(set(range(9))) == 8
    assert rules.completed_lines({0, 1, 2, 4, 6}) == 2  # 가로 0-1-2 + 대각 2-4-6


def test_card_phrase_ranges() -> None:
    assert rules.card_phrase(8, 9) == "빈칸 하나 없이 꽉 채운 하루."
    assert rules.card_phrase(1, 3) != rules.card_phrase(0, 1)


# ---------------------------------------------------------------- API (mock 모드)
def test_login_required(client) -> None:
    assert create(client, {}).status_code == 401
    assert client.get("/api/v1/bingo/bgb_000000000000").status_code == 401


def test_A1_not_ongoing_rejected(client, me) -> None:
    response = create(client, me[0], UPCOMING)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BINGO_NOT_ONGOING"


def test_A2_create_once_center_marked(client, me) -> None:
    first = create(client, me[0])
    assert first.status_code == 201
    board = first.json()
    assert board["done"] == 1 and board["lines"] == 0 and board["is_owner"] is True
    assert board["cells"][4]["marked"] is True and board["cells"][4]["label"] == "축제 도착"
    again = create(client, me[0])
    assert again.status_code == 200 and again.json()["board_id"] == board["board_id"]


def test_A3_other_user_cannot_see_or_mark(client, me) -> None:
    board_id = create(client, me[0]).json()["board_id"]
    other = register_and_login(client, "bingo_other")
    assert client.get(f"/api/v1/bingo/{board_id}", headers=other[0]).status_code == 404
    assert client.put(f"/api/v1/bingo/{board_id}/cells/0", headers=other[0]).status_code == 404
    assert client.get(f"/api/v1/bingo/{board_id}/card", headers=other[0]).status_code == 404


def test_A5_A6_mark_lines_center_fixed(client, me) -> None:
    board_id = create(client, me[0]).json()["board_id"]
    for cell in (0, 8):
        response = client.put(f"/api/v1/bingo/{board_id}/cells/{cell}", headers=me[0])
        assert response.status_code == 200
    body = client.put(f"/api/v1/bingo/{board_id}/cells/8", headers=me[0]).json()  # 같은 칸 다시: 그대로
    assert body["done"] == 3 and body["lines"] == 1 and body["cells"][0]["marked_by_me"] is True
    center = client.delete(f"/api/v1/bingo/{board_id}/cells/4", headers=me[0])
    assert center.status_code == 422 and center.json()["error"]["code"] == "BINGO_CENTER_FIXED"
    undone = client.delete(f"/api/v1/bingo/{board_id}/cells/8", headers=me[0]).json()
    assert undone["done"] == 2 and undone["lines"] == 0
    assert client.put(f"/api/v1/bingo/{board_id}/cells/9", headers=me[0]).status_code == 422


def test_A8_A9_close_and_card(client, me) -> None:
    board_id = create(client, me[0]).json()["board_id"]
    for cell in (0, 1, 2, 6):
        client.put(f"/api/v1/bingo/{board_id}/cells/{cell}", headers=me[0])
    closed = client.post(f"/api/v1/bingo/{board_id}/close", headers=me[0])
    assert closed.status_code == 200 and closed.json()["status"] == "closed"
    blocked = client.put(f"/api/v1/bingo/{board_id}/cells/3", headers=me[0])
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "BINGO_CLOSED"
    card = client.get(f"/api/v1/bingo/{board_id}/card", headers=me[0]).json()
    # 체크: 4(자동), 0, 1, 2, 6 → 5칸, 줄: 0-1-2, 2-4-6 → 2줄
    assert (card["done"], card["lines"], card["people"], card["closed"]) == (5, 2, 1, True)
    assert card["festival_name"] == "광화문 겨울빛 축제"
    assert card["phrase"] == rules.card_phrase(2, 5)
    # 마무리 뒤 새 판을 만들 수 있다
    assert create(client, me[0]).status_code == 201


def test_A112_reopen_keeps_marks_and_updates_card(client, me) -> None:
    board_id = create(client, me[0]).json()["board_id"]
    url = f"/api/v1/bingo/{board_id}"
    for cell in (0, 1, 2):
        client.put(f"{url}/cells/{cell}", headers=me[0])
    assert client.post(f"{url}/close", headers=me[0]).json()["can_reopen"] is True

    assert client.post(f"{url}/reopen").status_code == 401
    other = register_and_login(client, "bingo_re")
    assert client.post(f"{url}/reopen", headers=other[0]).status_code == 404

    opened = client.post(f"{url}/reopen", headers=me[0])
    assert opened.status_code == 200
    assert (opened.json()["status"], opened.json()["done"], opened.json()["lines"]) == ("active", 4, 1)
    assert client.post(f"{url}/reopen", headers=me[0]).status_code == 200   # 여러 번 눌러도 같다
    assert client.delete(f"{url}/cells/2", headers=me[0]).status_code == 200
    client.post(f"{url}/close", headers=me[0])
    card = client.get(f"{url}/card", headers=me[0]).json()
    assert (card["done"], card["lines"], card["closed"]) == (3, 0, True)


def test_A112_reopen_rejected_when_new_board_or_past_day(client, me) -> None:
    board_id = create(client, me[0]).json()["board_id"]
    url = f"/api/v1/bingo/{board_id}"
    client.post(f"{url}/close", headers=me[0])
    newer = create(client, me[0]).json()["board_id"]
    blocked = client.post(f"{url}/reopen", headers=me[0])
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "BINGO_ALREADY_ACTIVE"

    client.post(f"/api/v1/bingo/{newer}/close", headers=me[0])
    onsite.memory.boards[board_id].created_at -= timedelta(days=1)
    assert client.get(url, headers=me[0]).json()["can_reopen"] is False
    expired = client.post(f"{url}/reopen", headers=me[0])
    assert expired.status_code == 409 and expired.json()["error"]["code"] == "BINGO_REOPEN_EXPIRED"


def test_room_board_needs_db_in_mock_mode(client, me) -> None:
    response = create(client, me[0], room_id="crm_0000000000")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BINGO_ROOM_NEEDS_DB"


def test_A91_mine_lists_my_boards_active_first(client, me) -> None:
    mine = lambda headers: client.get(f"/api/v1/festivals/{ONGOING}/bingo/mine", headers=headers)  # noqa: E731
    assert mine({}).status_code == 401
    assert mine(me[0]).json() == {"boards": []}

    first = create(client, me[0]).json()["board_id"]
    client.put(f"/api/v1/bingo/{first}/cells/0", headers=me[0])
    boards = mine(me[0]).json()["boards"]
    assert [b["board_id"] for b in boards] == [first]
    assert boards[0]["status"] == "active" and boards[0]["done"] == 2

    # 마무리한 판은 오늘 것이면 남고, 새로 시작한 판이 앞에 온다
    client.post(f"/api/v1/bingo/{first}/close", headers=me[0])
    second = create(client, me[0]).json()["board_id"]
    assert [b["board_id"] for b in mine(me[0]).json()["boards"]] == [second, first]

    # 다른 사람 판은 보이지 않는다
    other = register_and_login(client, "bingo_m2")
    assert mine(other[0]).json() == {"boards": []}
    assert client.get("/api/v1/festivals/fst_999999/bingo/mine", headers=me[0]).status_code == 404


def test_A92_onsite_festivals_bingo_then_favorites(client, me) -> None:
    onsite = lambda headers: client.get("/api/v1/me/onsite-festivals", headers=headers)  # noqa: E731
    assert onsite({}).status_code == 401
    assert onsite(me[0]).json() == {"items": []}

    # 찜만 했을 때: 진행 중인 축제만 뜨고, 진행 전 축제는 빠진다
    client.put(f"/api/v1/me/favorites/{UPCOMING}", headers=me[0])
    client.put(f"/api/v1/me/favorites/{ONGOING}", headers=me[0])
    items = onsite(me[0]).json()["items"]
    assert [(i["festival_id"], i["reasons"]) for i in items] == [(ONGOING, ["favorite"])]

    # 빙고를 시작하면 이유에 bingo가 앞에 붙고 진행 칸 수가 온다
    board_id = create(client, me[0]).json()["board_id"]
    client.put(f"/api/v1/bingo/{board_id}/cells/0", headers=me[0])
    item = onsite(me[0]).json()["items"][0]
    assert item["festival_id"] == ONGOING and item["reasons"] == ["bingo", "favorite"] and item["bingo_done"] == 2

    # 마무리하면 빙고 이유는 빠진다(찜은 남음). 다른 사람에게는 보이지 않는다
    client.post(f"/api/v1/bingo/{board_id}/close", headers=me[0])
    assert onsite(me[0]).json()["items"][0]["reasons"] == ["favorite"]
    other = register_and_login(client, "bingo_m3")
    assert onsite(other[0]).json() == {"items": []}


# ---------------------------------------------------------------- 시연용 축제 지정 (ONSITE_DEMO_FESTIVAL_IDS)
def test_demo_festival_opens_bingo_and_onsite_pill(client, me, monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ONSITE_DEMO_FESTIVAL_IDS", "fst_999999")  # 목록에 없는 축제 → 그대로 막힘
    assert create(client, me[0], UPCOMING).status_code == 409

    monkeypatch.setenv("ONSITE_DEMO_FESTIVAL_IDS", UPCOMING)
    assert create(client, me[0], UPCOMING).status_code == 201
    client.put(f"/api/v1/me/favorites/{UPCOMING}", headers=me[0])
    items = client.get("/api/v1/me/onsite-festivals", headers=me[0]).json()["items"]
    assert [i["festival_id"] for i in items] == [UPCOMING]

    monkeypatch.setenv("APP_ENV", "prod")  # 운영에서는 시연 지정 무시
    assert client.get("/api/v1/me/onsite-festivals", headers=me[0]).json() == {"items": []}
