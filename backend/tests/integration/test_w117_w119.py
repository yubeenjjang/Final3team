from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, text
from starlette.websockets import WebSocketDisconnect

from api.auth.tokens import read_access_token
from api.ingestion.festivals.normalize import KST
from api.realtime import chat_socket
from api.services import chat as chat_service

from ..api.test_chat import connect_url, send, subscribe
from .conftest import auth_header, checked
from .test_screen_flows import API, AUTH, POSTS, ROOMS, accept_friend, direct_body, friend_request

pytestmark = pytest.mark.db
FIRST_PLACE = {"name": "정문", "address": "축제 광장", "lat": 37.5, "lng": 127.0, "guide": "정문 앞"}
NEW_PLACE = {"name": "후문", "address": "축제 광장 북쪽", "lat": 37.6, "lng": 127.1, "guide": "후문 안내소 옆"}
PLACE_MESSAGE = "만남 장소가 변경됐어요."
INBOX = f"{API}/me/notifications"


@pytest.fixture
def companion(browser, festivals, register):
    owner = register()
    created = checked(browser.request("POST", POSTS, headers=owner.headers, json={
        "festival_id": festivals[0]["public"], "meet_at": (datetime.now(KST) + timedelta(days=1)).isoformat(),
        "capacity": 3,
    }), 201)
    return owner, created["post_id"], created["room_id"]


def apply(request, post, candidate):
    return checked(request("POST", f"{POSTS}/{post}/applications", headers=candidate.headers, json={}),
                   201)["application_id"]


def approve(request, owner, application):
    path = f"{API}/companion-applications/{application}/approve"
    assert checked(request("POST", path, headers=owner.headers), 200)["status"] == "approved"


def history(request, room, headers, **params):
    return checked(request("GET", f"{ROOMS}/{room}/messages", headers=headers, params=params), 200)


def place_alerts(request, headers):
    inbox = checked(request("GET", INBOX, headers=headers), 200)
    return [row for row in inbox["items"] if row["type"] == "meeting_place_changed"]


def test_db_meeting_place_emits_events_only_on_change(browser, companion, register, service_db):
    request = browser.request
    owner, post, room = companion
    first, second, disabled, pending = (register() for _ in range(4))
    place = f"{POSTS}/{post}/meeting-place"

    def place_messages(headers):
        return [row for row in history(request, room, headers, after_seq=0)["items"]
                if row["body"] == PLACE_MESSAGE]

    saved = checked(request("PUT", place, headers=owner.headers, json=FIRST_PLACE), 200)
    initial, = place_messages(owner.headers)
    assert (initial["seq"], initial["msg_type"], initial["sender_id"]) == (1, "system", None)
    assert all(not place_alerts(request, person.headers) for person in (owner, first, second, disabled, pending))

    apply(request, post, pending)
    for member in (first, second, disabled):
        approve(request, owner, apply(request, post, member))
    with service_db.begin() as db:
        db.execute(text("UPDATE public.users SET status = 'disabled' WHERE user_id = :uid"),
                   {"uid": disabled.user_id})
    assert place_alerts(request, first.headers) == place_alerts(request, second.headers) == []

    changed = checked(request("PUT", place, headers=owner.headers, json=NEW_PLACE), 200)
    latest = changed["updated_at"]
    assert datetime.fromisoformat(latest) > datetime.fromisoformat(saved["updated_at"])
    assert checked(request("GET", place, headers=owner.headers), 200) == {**NEW_PLACE, "updated_at": latest}
    messages = place_messages(owner.headers)
    assert len(messages) == 2 and messages[0] == initial
    current = messages[1]
    assert (current["seq"], current["msg_type"], current["sender_id"]) == (5, "system", None)
    alerts = []
    for member in (first, second):
        assert checked(request("GET", place, headers=member.headers), 200) == {**NEW_PLACE, "updated_at": latest}
        assert place_messages(member.headers) == [current]
        alert, = place_alerts(request, member.headers)
        assert (alert["ref_type"], alert["ref_id"], alert["read_at"]) == ("companion_post", post, None)
        alerts.append(alert)

    before_retry = history(request, room, owner.headers, after_seq=0)
    assert checked(request("PUT", place, headers=owner.headers, json=NEW_PLACE), 200) == changed
    assert history(request, room, owner.headers, after_seq=0) == before_retry
    assert [place_alerts(request, person.headers) for person in (first, second)] == [[alert] for alert in alerts]
    with service_db.connect() as db:
        recipients = db.scalars(text("""
            SELECT user_id FROM public.notifications
            WHERE type = 'meeting_place_changed' AND ref_id = :post
        """), {"post": post}).all()
    assert sorted(recipients) == sorted([first.user_id, second.user_id])


@pytest.mark.parametrize("table", ["chat_messages", "notifications"])
def test_db_meeting_place_rolls_back_failed_event_insert(browser, companion, register, service_db, table):
    request = browser.request
    owner, post, room = companion
    member = register()
    place = f"{POSTS}/{post}/meeting-place"
    checked(request("PUT", place, headers=owner.headers, json=FIRST_PLACE), 200)
    approve(request, owner, apply(request, post, member))
    checked(request("PUT", place, headers=owner.headers, json=NEW_PLACE), 200)

    def snapshot():
        with service_db.connect() as db:
            seq = db.scalar(text("SELECT last_seq FROM public.chat_rooms WHERE room_id = :room"), {"room": room})
            notifications = db.execute(text("""
                SELECT notification_id, user_id, type, ref_type, ref_id FROM public.notifications
                WHERE ref_id = :post ORDER BY notification_id
            """), {"post": post}).all()
        return (checked(request("GET", place, headers=member.headers), 200), seq,
                history(request, room, owner.headers, after_seq=0), notifications)

    def invalid_insert(conn, cursor, statement, parameters, context, executemany):
        if f"INSERT INTO public.{table} " in statement:
            # 비정상 타입으로 실제 PostgreSQL CHECK 제약을 실패시킨다.
            if table == "chat_messages":
                statement = statement.replace("'system'", "'invalid'")
            else:
                parameters = {**parameters, "event": "invalid"}
        return statement, parameters

    failures = []

    def record_failure(context):
        error = context.original_exception
        failures.append((error.sqlstate, error.diag.table_name))

    before = snapshot()
    event.listen(service_db, "before_cursor_execute", invalid_insert, retval=True)
    event.listen(service_db, "handle_error", record_failure)
    try:
        checked(request("PUT", place, headers=owner.headers, json=FIRST_PLACE), 500, "INTERNAL_SERVER_ERROR")
    finally:
        event.remove(service_db, "handle_error", record_failure)
        event.remove(service_db, "before_cursor_execute", invalid_insert)
    assert failures == [("23514", table)]
    assert snapshot() == before

    # 실패한 순번을 건너뛰지 않고 재시도를 처리한다.
    checked(request("PUT", place, headers=owner.headers, json=FIRST_PLACE), 200)
    saved, seq, messages, notifications = snapshot()
    assert {key: saved[key] for key in FIRST_PLACE} == FIRST_PLACE
    assert seq == before[1] + 1 == messages["items"][-1]["seq"]
    assert len(notifications) == len(before[3]) + 1


def test_db_meeting_place_permissions(browser, companion, register):
    request = browser.request
    owner, post, _ = companion
    outsider, pending, member = (register() for _ in range(3))
    place = f"{POSTS}/{post}/meeting-place"
    saved = checked(request("PUT", place, headers=owner.headers, json=FIRST_PLACE), 200)
    apply(request, post, pending)
    approve(request, owner, apply(request, post, member))

    for headers, status, code in (({}, 401, "UNAUTHORIZED"), (outsider.headers, 403, "FORBIDDEN"),
                                  (pending.headers, 403, "FORBIDDEN")):
        checked(request("GET", place, headers=headers), status, code)
        checked(request("PUT", place, headers=headers, json=NEW_PLACE), status, code)
    checked(request("PUT", place, headers=member.headers, json=NEW_PLACE), 403, "FORBIDDEN")
    for person in (owner, member):
        assert checked(request("GET", place, headers=person.headers), 200) == {
            **FIRST_PLACE, "updated_at": saved["updated_at"],
        }


def assert_chat_http_denied(request, room, headers, *, status=403, code="FORBIDDEN"):
    for params in ({"after_seq": 0}, {"before_seq": 100}):
        checked(request("GET", f"{ROOMS}/{room}/messages", headers=headers, params=params), status, code)
    checked(request("POST", f"{ROOMS}/{room}/read", headers=headers, json={"seq": 1}), status, code)


def assert_chat_socket_denied(socket, room):
    subscribe(socket, room, 0)
    assert socket.receive_json() == {"type": "error", "code": "FORBIDDEN"}
    assert send(socket, room, "denied-send", "권한 없는 전송") == {
        "type": "error", "code": "FORBIDDEN", "client_message_id": "denied-send",
    }


def send_message(socket, room, client_id, body):
    ack = send(socket, room, client_id, body)
    assert (ack["type"], ack["client_message_id"]) == ("ack", client_id)
    return ack["seq"]


def assert_socket_message(socket, room, seq, body):
    event = socket.receive_json()
    assert (event["type"], event["room_id"], event["seq"], event["body"]) == ("message", room, seq, body)


def assert_socket_queue_drained(socket):
    # 잘못된 요청에 대한 응답을 경계로 앞선 구독의 추가 메시지가 없음을 확인한다.
    socket.send_json({"type": "subscribe"})
    assert socket.receive_json() == {"type": "error", "code": "VALIDATION_ERROR"}


def create_group(request, owner, *invitees):
    for invitee in invitees:
        accept_friend(request, invitee, friend_request(request, owner, invitee))
    return checked(request("POST", ROOMS, headers=owner.headers, json={
        "type": "friend_group", "name": "친구들", "invitee_ids": [str(person.user_id) for person in invitees],
    }), 201)["room_id"]


def test_db_companion_applicant_cannot_use_chat_until_approved(browser, companion, register):
    request, client = browser.request, browser.sockets
    owner, post, room = companion
    candidate = register()
    application = apply(request, post, candidate)
    with client.websocket_connect(connect_url(client, owner.headers)) as host:
        old_seq = send_message(host, room, "before-approval", "승인 전 메시지")
        assert_chat_http_denied(request, room, candidate.headers)
        with client.websocket_connect(connect_url(client, candidate.headers)) as guest:
            assert_chat_socket_denied(guest, room)
            approve(request, owner, application)
            new_seq = send_message(host, room, "after-approval", "승인 후 메시지")
            assert new_seq > old_seq
            page = history(request, room, candidate.headers, after_seq=0)
            joined, current = page["items"]
            assert (joined["seq"], joined["msg_type"], joined["body"]) == (
                old_seq + 1, "system", "새 참여자가 동행에 합류했어요.",
            )
            assert (current["seq"], current["body"]) == (new_seq, "승인 후 메시지")
            assert page["has_more"] is False
            assert history(request, room, candidate.headers, before_seq=joined["seq"]) == {
                "items": [], "has_more": False,
            }
            # 비동기 승인 알림을 받은 뒤 같은 연결에서 다시 구독한다.
            notification = guest.receive_json()
            assert (notification["type"], notification["notification"]["type"]) == (
                "notification", "companion_approved",
            )
            subscribe(guest, room, 0)
            assert_socket_message(guest, room, joined["seq"], joined["body"])
            assert_socket_message(guest, room, new_seq, "승인 후 메시지")
            assert_socket_queue_drained(guest)
    checked(request("POST", f"{ROOMS}/{room}/read", headers=candidate.headers, json={"seq": new_seq}), 204)


def test_db_group_invitee_history_pages_and_reconnect_start_at_join(browser, register):
    request, client = browser.request, browser.sockets
    owner, first, second, guest = (register() for _ in range(4))
    room = create_group(request, owner, first, second)
    accept_friend(request, guest, friend_request(request, owner, guest))
    path = f"{ROOMS}/{room}"

    with client.websocket_connect(connect_url(client, owner.headers)) as host:
        assert send_message(host, room, "before-invite", "초대 전") == 1
        invitation = checked(request("POST", f"{path}/invitations", headers=owner.headers,
                                     json={"invitee_ids": [str(guest.user_id)]}), 200)
        invited, = invitation["invited"]
        assert (invited["user_id"], invited["status"]) == (str(guest.user_id), "invited")
        assert send_message(host, room, "before-accept", "초대 후 수락 전") == 2
        assert_chat_http_denied(request, room, guest.headers)
        with client.websocket_connect(connect_url(client, guest.headers)) as socket:
            assert_chat_socket_denied(socket, room)
            assert checked(request("POST", f"{path}/accept", headers=guest.headers), 200)["my_status"] == "joined"
            subscribe(socket, room, 0)
            assert send_message(host, room, "after-accept-1", "입장 후 첫 메시지") == 3
            assert_socket_message(socket, room, 3, "입장 후 첫 메시지")
            assert_socket_queue_drained(socket)

        assert send_message(host, room, "after-accept-2", "입장 후 두 번째 메시지") == 4
        assert send_message(host, room, "after-accept-3", "입장 후 세 번째 메시지") == 5

    def assert_page(cursor, boundary, seqs, more):
        page = history(request, room, guest.headers, limit=2, **{cursor: boundary})
        assert [row["seq"] for row in page["items"]] == seqs
        assert page["has_more"] is more

    assert_page("after_seq", 0, [3, 4], True)
    assert_page("after_seq", 4, [5], False)
    assert_page("before_seq", 6, [4, 5], True)
    assert_page("before_seq", 4, [3], False)
    assert_page("before_seq", 3, [], False)
    checked(request("POST", f"{path}/read", headers=guest.headers, json={"seq": 5}), 204)

    with client.websocket_connect(connect_url(client, guest.headers)) as reconnected:
        subscribe(reconnected, room, 3)
        assert_socket_message(reconnected, room, 4, "입장 후 두 번째 메시지")
        assert_socket_message(reconnected, room, 5, "입장 후 세 번째 메시지")
        assert_socket_queue_drained(reconnected)


@pytest.mark.parametrize("reason", ["left", "removed", "blocked", "deleted"])
def test_db_chat_access_revocation_reaches_both_connections(browser, register, service_db, monkeypatch, tmp_path, reason):
    request, client = browser.request, browser.sockets
    owner, member = register(), register()
    other_device = checked(request("POST", f"{AUTH}/login", json=member.credentials), 200)
    other_headers = auth_header(other_device)
    accept_friend(request, member, friend_request(request, owner, member))
    room = checked(request("POST", ROOMS, headers=owner.headers, json=direct_body(member)), 201)["room_id"]
    old_ticket = connect_url(client, member.headers) if reason == "deleted" else None
    monkeypatch.setenv("WITHDRAWAL_LOG_PATH", str(tmp_path / "withdrawals.jsonl"))

    with client.websocket_connect(connect_url(client, owner.headers)) as host:
        seq = send_message(host, room, "before-removal", "권한 변경 전")
        with (client.websocket_connect(connect_url(client, member.headers)) as first,
              client.websocket_connect(connect_url(client, other_headers)) as second):
            for socket in (first, second):
                subscribe(socket, room, 0)
                assert_socket_message(socket, room, seq, "권한 변경 전")

            if reason == "left":
                checked(request("POST", f"{ROOMS}/{room}/leave", headers=member.headers), 200)
            elif reason == "removed":
                with service_db.begin() as db:
                    changed = db.execute(text("""
                        UPDATE public.chat_members SET status = 'removed', left_at = clock_timestamp()
                        WHERE room_id = :room AND user_id = :member AND status = 'joined'
                    """), {"room": room, "member": member.user_id})
                    assert changed.rowcount == 1
            elif reason == "blocked":
                checked(request("PUT", f"{API}/me/blocks/{member.user_id}", headers=owner.headers, json={}), 200)
            else:
                checked(request("DELETE", f"{API}/me", headers=member.headers,
                                json={"password": member.credentials["password"]}), 204)

            for socket in (first, second):
                if reason == "blocked":
                    assert socket.receive_json() == {"type": "room_status", "room_id": room, "status": "closed"}
                assert socket.receive_json() == {"type": "unsubscribed", "room_id": room, "reason": reason}
                if reason == "deleted":
                    socket.send_json({"type": "send", "room_id": room, "client_message_id": "revoked-send",
                                      "body": "탈퇴 후 전송"})
                    with pytest.raises(WebSocketDisconnect) as closed:
                        socket.receive_json()
                    assert closed.value.code == 4403
                else:
                    assert_chat_socket_denied(socket, room)

    for headers in (member.headers, other_headers):
        if reason == "deleted":
            assert_chat_http_denied(request, room, headers, status=401, code="UNAUTHORIZED")
            checked(request("POST", f"{API}/ws-tickets", headers=headers, json={}), 401, "UNAUTHORIZED")
        else:
            assert_chat_http_denied(request, room, headers)
            with client.websocket_connect(connect_url(client, headers)) as reconnected:
                assert_chat_socket_denied(reconnected, room)
    if old_ticket:
        with client.websocket_connect(old_ticket) as socket, pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4403
    if reason in ("left", "removed"):
        rooms = checked(request("GET", f"{API}/me/chat-rooms", headers=member.headers), 200)
        assert room not in {entry["room_id"] for entry in rooms["items"]}
    with service_db.connect() as db:
        assert db.scalar(text("SELECT last_seq FROM public.chat_rooms WHERE room_id = :room"), {"room": room}) == seq


def test_db_access_expiry_with_live_ticket_then_refresh_recovers_cursor(browser, register, monkeypatch):
    request, client = browser.request, browser.sockets
    monkeypatch.setenv("ACCESS_JWT_TTL_MIN", "1")
    owner, member = register(), register()
    accept_friend(request, member, friend_request(request, owner, member))
    room = checked(request("POST", ROOMS, headers=owner.headers, json=direct_body(member)), 201)["room_id"]
    expiry = read_access_token(member.headers["Authorization"]).expires_at
    ticket_clock = [0.0]
    monkeypatch.setattr(chat_socket, "tickets", chat_socket.MemoryTickets(clock=lambda: ticket_clock[0]))

    with client.websocket_connect(connect_url(client, owner.headers)) as host:
        assert send_message(host, room, "initial-message", "마지막 수신 메시지") == 1
        with client.websocket_connect(connect_url(client, member.headers)) as guest:
            subscribe(guest, room, 0)
            assert_socket_message(guest, room, 1, "마지막 수신 메시지")
        url = connect_url(client, member.headers)
        assert send_message(host, room, "missed-message", "연결이 끊긴 동안 생성") == 2

    ticket_clock[0] = 1.0
    monkeypatch.setattr(chat_service, "time", lambda: expiry)
    # HTTP JWT 검증과 WS 세션 검증의 시각을 각각 Access 만료 시각에 맞춘다.
    class AccessClock:
        @staticmethod
        def now(tz):
            return datetime.fromtimestamp(expiry, tz)

    monkeypatch.setattr("jwt.api_jwt.datetime", AccessClock)
    with client.websocket_connect(url) as socket, pytest.raises(WebSocketDisconnect) as closed:
        socket.receive_json()
    assert closed.value.code == 4403
    checked(request("POST", f"{API}/ws-tickets", headers=member.headers, json={}), 401, "UNAUTHORIZED")

    monkeypatch.setenv("ACCESS_JWT_TTL_MIN", "30")
    fresh = checked(request("POST", f"{AUTH}/refresh", json={"refresh_token": member.login["refresh_token"]}), 200)
    fresh_headers = auth_header(fresh)
    assert read_access_token(fresh_headers["Authorization"]).expires_at > expiry
    with client.websocket_connect(connect_url(client, fresh_headers)) as reconnected:
        subscribe(reconnected, room, 1)
        assert_socket_message(reconnected, room, 2, "연결이 끊긴 동안 생성")
        assert_socket_queue_drained(reconnected)
