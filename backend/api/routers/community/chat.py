import asyncio
from collections import OrderedDict
from time import monotonic

from typing import Annotated, cast, get_args

import httpx2
from fastapi import APIRouter, Depends, Path, Query, Response
from starlette.concurrency import run_in_threadpool

from api.deps import AuthenticatedSession
from api.errors import ApiError
from api.providers.kakao_places import search_meeting_places
from api.realtime import chat_socket as realtime
from api.repositories import chat as repository
from api.routers.community import companions
from api.schemas.chat import (
    MAX_BIGINT, ROOM_ID_PATTERN, Action, EmptyBody, Invitations, MeetingPlaceCandidates, MeetingPlaceSearch,
    ReadRoom, RenameRoom, RoomCreate, RoomFilter, RoomMembers,
)
from api.schemas.companions import MeetingPlace, MeetingPlaceDetail, MeetingPlaceUndecided
from api.services import mock_chat
from api.services.chat import ChatRooms as ChatRooms
from api.services.chat import ChatUser
from api.services.meeting_place_keyword import MeetingPlaceAnalysisUnavailable, meeting_place_keyword

router = APIRouter()
RoomPath = Annotated[str, Path(pattern=ROOM_ID_PATTERN)]
QuerySeq = Annotated[int, Query(ge=0, le=MAX_BIGINT)]
_ROOM_ACTIONS = get_args(Action)


def room_action(action: Annotated[str, Path(json_schema_extra={"enum": list(_ROOM_ACTIONS)})]) -> Action:
    if action not in _ROOM_ACTIONS:
        raise ApiError(404, "NOT_FOUND", "요청한 주소를 찾을 수 없습니다.")
    return cast(Action, action)


@router.get("/me/chat-rooms")
async def list_rooms(user: ChatUser, auth: AuthenticatedSession, filter: RoomFilter = "all") -> dict:
    if auth:
        rooms = await repository.list_rooms(auth[1], user.user_id, filter)
    else:
        rooms = await run_in_threadpool(companions.memory.list_chat_rooms, user.user_id, filter)
    if not rooms:
        return {"items": [], "empty_hint": "동행을 찾거나 친구를 추가해 보세요"}
    return {"items": rooms}


@router.post("/chat-rooms", status_code=201)
async def create_room(request: RoomCreate, response: Response, user: ChatUser) -> dict:
    store = repository.ChatRooms if user.claims else mock_chat.mock_rooms
    room_id, created = await run_in_threadpool(store.create, user.user_id, request)
    if not created:
        response.status_code = 200
    elif request.type == "friend_group":
        for invitee in request.invitee_ids:
            await realtime.publish(realtime.user_topic(invitee))
    return {"room_id": room_id}


@router.post("/chat-rooms/{room_id}/invitations")
async def invite(room_id: RoomPath, request: Invitations, user: ChatUser) -> dict:
    store = repository.ChatRooms if user.claims else mock_chat.mock_rooms
    invited = await run_in_threadpool(store.invite, user.user_id, room_id, request.invitee_ids)
    for member in invited:
        await realtime.publish(realtime.user_topic(member["user_id"]))
    return {"room_id": room_id, "invited": invited}


@router.post("/chat-rooms/{room_id}/read", status_code=204)
async def mark_read(room_id: RoomPath, request: ReadRoom, user: ChatUser) -> Response:
    store = repository.ChatRooms if user.claims else mock_chat.mock_rooms
    await run_in_threadpool(store.read, user.user_id, room_id, request.seq)
    return Response(status_code=204)


# Store candidate results briefly in this API process. Room authorization happens before lookup.
_place_cache: OrderedDict[tuple, tuple[float, MeetingPlaceCandidates]] = OrderedDict()
_place_pending: dict[tuple, asyncio.Task[MeetingPlaceCandidates]] = {}


async def _map_candidates(query: str) -> MeetingPlaceCandidates:
    try:
        items = await search_meeting_places(query)
    except (httpx2.HTTPError, OSError, ValueError):
        return MeetingPlaceCandidates(query=query, items=[], unavailable=True)
    return MeetingPlaceCandidates(query=query, items=items)


async def _analyze_message_place(key: tuple, body: str) -> MeetingPlaceCandidates:
    try:
        try:
            query = await meeting_place_keyword(body)
        except MeetingPlaceAnalysisUnavailable:
            return MeetingPlaceCandidates(query=None, items=[], unavailable=True)
        result = await _map_candidates(query) if query else MeetingPlaceCandidates(query=None, items=[])
        if not result.unavailable:
            _place_cache[key] = (monotonic() + 180, result)
            _place_cache.move_to_end(key)
            if len(_place_cache) > 512:
                _place_cache.popitem(last=False)
        return result
    finally:
        _place_pending.pop(key, None)


async def _message_place(key: tuple, body: str) -> MeetingPlaceCandidates:
    cached = _place_cache.get(key)
    if cached and cached[0] > monotonic():
        return cached[1]
    task = _place_pending.get(key)
    if task is None:
        task = asyncio.create_task(_analyze_message_place(key, body))
        _place_pending[key] = task
    return await asyncio.shield(task)


@router.get("/chat-rooms/{room_id}/meeting-place")
async def get_direct_meeting_place(
    room_id: RoomPath, user: ChatUser, auth: AuthenticatedSession,
) -> MeetingPlaceDetail | MeetingPlaceUndecided:
    if auth:
        return await repository.get_direct_meeting_place(auth[1], room_id)
    return await run_in_threadpool(mock_chat.mock_rooms.get_direct_meeting_place, user.user_id, room_id)


@router.put("/chat-rooms/{room_id}/meeting-place")
async def set_direct_meeting_place(room_id: RoomPath, request: MeetingPlace, user: ChatUser) -> MeetingPlaceDetail:
    store = repository.ChatRooms if user.claims else mock_chat.mock_rooms
    result = await run_in_threadpool(store.set_direct_meeting_place, user.user_id, room_id, request)
    await realtime.publish(realtime.room_topic(room_id))
    return result


@router.post("/chat-rooms/{room_id}/meeting-place/candidates")
async def meeting_place_candidates(
    room_id: RoomPath, request: MeetingPlaceSearch, user: ChatUser, auth: AuthenticatedSession,
) -> MeetingPlaceCandidates:
    rooms = (
        await repository.list_rooms(auth[1], user.user_id, "all") if auth else
        await run_in_threadpool(companions.memory.list_chat_rooms, user.user_id, "all")
    )
    room = next((item for item in rooms if item["room_id"] == room_id), None)
    if not room or room["my_status"] != "joined":
        raise repository.forbidden()
    is_direct = room.get("room_type") == "direct"
    if not is_direct and not room.get("companion_post_id"):
        raise repository.forbidden()
    if is_direct:
        if auth:
            _, denied = await repository.room_access(auth[1], user.user_id, room_id)
        else:
            _, denied = await run_in_threadpool(mock_chat.mock_rooms.room_access, user.user_id, room_id)
        if denied:
            raise repository.forbidden()
    if room["status"] != "active":
        raise repository.read_only()

    query = request.query
    if request.message_seq is not None:
        if auth:
            if not is_direct:
                _, denied = await repository.room_access(auth[1], user.user_id, room_id)
                if denied:
                    raise repository.forbidden()
            items, _ = await repository.messages(auth[1], room_id, request.message_seq - 1, None, 1)
        else:
            items, _ = mock_chat.mock_rooms.messages(user.user_id, room_id, request.message_seq - 1, None, 1)
        if not items or items[0]["seq"] != request.message_seq or items[0]["msg_type"] != "text":
            raise ApiError(404, "MESSAGE_NOT_FOUND", "선택한 메시지를 찾을 수 없어요.")
        item = items[0]
        return await _message_place((room_id, item["message_id"], item["seq"]), item["body"])

    assert query is not None
    return await _map_candidates(query)


@router.get("/chat-rooms/{room_id}/members")
async def members(room_id: RoomPath, user: ChatUser, auth: AuthenticatedSession) -> RoomMembers:
    if auth:
        items = await repository.list_members(auth[1], user.user_id, room_id)
    else:
        items = await run_in_threadpool(mock_chat.mock_rooms.list_members, user.user_id, room_id)
    return RoomMembers(items=items)


# Keep the action route after the literal POST routes.
@router.post("/chat-rooms/{room_id}/{action}")
async def act(room_id: RoomPath, action: Annotated[Action, Depends(room_action)], user: ChatUser) -> dict:
    store = repository.ChatRooms if user.claims else mock_chat.mock_rooms
    status, _ = await run_in_threadpool(store.act, user.user_id, room_id, action)
    await realtime.publish(realtime.room_topic(room_id))
    return {"room_id": room_id, "my_status": status}


@router.patch("/chat-rooms/{room_id}")
async def rename(room_id: RoomPath, request: RenameRoom, user: ChatUser) -> dict:
    store = repository.ChatRooms if user.claims else mock_chat.mock_rooms
    await run_in_threadpool(store.rename, user.user_id, room_id, request.name)
    return {"room_id": room_id, "name": request.name}


@router.get("/chat-rooms/{room_id}/messages")
async def history(
    room_id: RoomPath, user: ChatUser, auth: AuthenticatedSession,
    after_seq: QuerySeq | None = None, before_seq: QuerySeq | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    if auth:
        _, denied = await repository.room_access(auth[1], user.user_id, room_id)
        if denied:
            raise repository.forbidden()
        items, more = await repository.messages(auth[1], room_id, after_seq, before_seq, limit)
    else:
        items, more = mock_chat.mock_rooms.messages(user.user_id, room_id, after_seq, before_seq, limit)
    return {"items": items, "has_more": more}


@router.post("/ws-tickets", status_code=201)
async def ticket(request: EmptyBody, user: ChatUser, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"ticket": realtime.tickets.issue(user), "expires_in": realtime.TICKET_TTL}
