from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from api.errors import ApiError
from api.routers.community import chat
from api.schemas.chat import MeetingPlaceSearch
from api.schemas.companions import MeetingPlace
from api.services import meeting_place_keyword as keyword_service

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


ROOM = "crm_test007"
AUTH = (None, object())
USER = SimpleNamespace(user_id="fixture-user")


@pytest.fixture
def providers(monkeypatch):
    chat._place_cache.clear()
    rooms = AsyncMock(return_value=[{
        "room_id": ROOM, "my_status": "joined", "companion_post_id": "cpo_test007", "status": "active",
    }])
    access = AsyncMock(return_value=("active", None))
    messages = AsyncMock(return_value=([{"seq": 4, "message_id": 12, "msg_type": "text", "body": "여의나루역 2번 출구에서 만날까요?"}], False))
    extractor = AsyncMock(return_value="여의나루역 2번 출구")
    search = AsyncMock(return_value=[MeetingPlace(name="여의나루역 2번 출구", address="서울", lat=37.5, lng=127)])
    monkeypatch.setattr(chat.repository, "list_rooms", rooms)
    monkeypatch.setattr(chat.repository, "room_access", access)
    monkeypatch.setattr(chat.repository, "messages", messages)
    monkeypatch.setattr(chat, "meeting_place_keyword", extractor)
    monkeypatch.setattr(chat, "search_meeting_places", search)
    return SimpleNamespace(rooms=rooms, access=access, messages=messages, extractor=extractor, search=search)


async def test_selected_message_searches_kakao_with_extracted_keyword(providers):
    result = await chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(message_seq=4), USER, AUTH)
    assert result.query == "여의나루역 2번 출구"
    assert result.items[0].name == result.query
    providers.messages.assert_awaited_once_with(AUTH[1], ROOM, 3, None, 1)
    providers.extractor.assert_awaited_once_with("여의나루역 2번 출구에서 만날까요?")
    providers.search.assert_awaited_once_with(result.query)


async def test_unapproved_member_cannot_send_chat_text_to_place_providers(providers):
    providers.rooms.return_value[0]["my_status"] = "invited"
    with pytest.raises(ApiError) as caught:
        await chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(message_seq=4), USER, AUTH)
    assert caught.value.status == 403
    providers.extractor.assert_not_called()
    providers.search.assert_not_called()


async def test_missing_or_different_message_cannot_be_extracted(providers):
    providers.messages.return_value[0][0]["seq"] = 5
    with pytest.raises(ApiError) as caught:
        await chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(message_seq=4), USER, AUTH)
    assert caught.value.status == 404
    providers.extractor.assert_not_called()


async def test_direct_search_keeps_query_if_provider_is_unavailable(providers):
    providers.search.side_effect = ValueError("quota")
    result = await chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(query="여의나루역"), USER, AUTH)
    assert result.query == "여의나루역" and result.items == [] and result.unavailable
    providers.extractor.assert_not_called()


async def test_only_proposed_public_place_is_sent_to_map_and_duplicate_requests_share_lookup(providers):
    import asyncio

    requests = await asyncio.gather(
        chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(message_seq=4), USER, AUTH),
        chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(message_seq=4), USER, AUTH),
    )
    assert requests[0] == requests[1]
    providers.extractor.assert_awaited_once()
    providers.search.assert_awaited_once()


async def test_non_proposal_does_not_call_map(providers):
    providers.extractor.return_value = None
    result = await chat.meeting_place_candidates(ROOM, MeetingPlaceSearch(message_seq=4), USER, AUTH)
    assert result.query is None and result.items == [] and not result.unavailable
    providers.search.assert_not_called()


@pytest.mark.parametrize("provider", ["mock", None])
async def test_mock_or_unset_provider_does_not_construct_openai_client(monkeypatch, provider):
    if provider is None:
        monkeypatch.delenv("ASSISTANT_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("ASSISTANT_PROVIDER", provider)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    factory = Mock(side_effect=AssertionError("Network client must not be constructed"))
    monkeypatch.setattr(keyword_service.httpx2, "AsyncClient", factory)

    with pytest.raises(keyword_service.MeetingPlaceAnalysisUnavailable):
        await keyword_service.meeting_place_keyword("서울역에서 만날까요?")

    factory.assert_not_called()
