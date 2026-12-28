import json
from time import perf_counter

import pytest
from redis import Redis

from agents.conversation_memory import ConversationMemory
from agents.user_handoff import classify_a06_message, prepare_user_handoff
from api.schemas.assistant import AssistantRequest
from api.mocks.store import assistant_runs
from api.services.assistant_destination import destination_key, with_inferred_destination

from .test_assistant_internal_route import FakeRedis, QUERY


@pytest.mark.parametrize(('message', 'destination', 'lane'), [
    ('서울역으로 가는 길 알려줘', '서울역', 'supervisor'),
    ('서울역까지 가는 길 알려줘', '서울역', 'supervisor'),
    ('서울역에 가는 길 알려줘', '서울역', 'supervisor'),
    ('서울역 가는 길 알려줘', '서울역', 'supervisor'),
    ('서울역으로 어떻게 가?', '서울역', 'supervisor'),
    ('서울역 어떻게 가?', '서울역', 'supervisor'),
    ('서울역(으로) 어떻게 가?', '서울역', 'supervisor'),
    ('서울역으로 가고 싶어', '서울역', 'supervisor'),
    ('서울역 가려면 어떻게 해?', '서울역', 'supervisor'),
    ('서울역으로 귀가하고 싶어', '서울역', 'supervisor'),
    ('서울시청으로 가는 길', '서울시청', 'supervisor'),
    ('홍대로 가는 길', '홍대', 'supervisor'),
    ('인천공항까지 가는 길', '인천공항', 'supervisor'),
    ('해운대 가는 길', '해운대', 'supervisor'),
    ('서울 시청까지', '서울 시청', 'supervisor'),
    ('서울시청으로', '서울시청', 'supervisor'),
    ('홍대로', '홍대', 'supervisor'),
    ('인천공항까지', '인천공항', 'supervisor'),
    ('부산 서면역으로 가는 길', '부산 서면역', 'supervisor'),
    ('부산 서면역까지 버스로 어떻게 가?', '부산 서면역', 'supervisor'),
    ('강남구 역삼동으로 가는 길', '강남구 역삼동', 'supervisor'),
    ('경기도 수원시 광교중앙역으로 어떻게 가?', '경기도 수원시 광교중앙역', 'supervisor'),
    ('축제 끝나고 수원역까지 가는 방법', '수원역', 'supervisor'),
    ('축제에서 서울역까지 가는 길', '서울역', 'supervisor'),
    ('행사장에서 서울역까지 가는 길', '서울역', 'supervisor'),
    ('축제주소에서 서울역까지 가는 길', '서울역', 'supervisor'),
    ('여기서 서울역까지 가는 길', '서울역', 'supervisor'),
    ('버스로 서울역까지 가는 길', '서울역', 'supervisor'),
    ('집으로 가는 길', None, 'supervisor'),
    ('우리집에 가는 길', None, 'supervisor'),
    ('숙소까지 가는 길', None, 'supervisor'),
    ('호텔에 어떻게 가?', None, 'clarify'),
    ('회사로 가는 길', None, 'supervisor'),
    ('서울 우리 집으로 가는 길', None, 'supervisor'),
    ('부산 숙소까지 가는 길', None, 'supervisor'),
    ('시청으로 가는 길', None, 'supervisor'),
    ('거기/여기/이쪽으로 가는 길', None, 'supervisor'),
    ('거기까지 가는 길', None, 'supervisor'),
    ('여기로 가는 길', None, 'supervisor'),
    ('이쪽으로 가는 길', None, 'supervisor'),
    ('버스로 가는 길', None, 'supervisor'),
    ('지하철로 가는 길', None, 'supervisor'),
    ('차로 가는 길', None, 'supervisor'),
    ('도보로 가는 길', None, 'supervisor'),
    ('빠른 길로 가는 길', None, 'supervisor'),
    ('덜 붐비는 길로 가는 길', None, 'supervisor'),
    ('세종대로 가는 길', None, 'supervisor'),
    ('세종대로까지 가는 길', '세종대로', 'supervisor'),
    ('친구한테 가는 길', None, 'supervisor'),
    ('이 축제 어떻게 가?', None, 'supervisor'),
    ('서울빛초롱축제 가는 길', None, 'supervisor'),
    ('행사장으로 가는 길', None, 'supervisor'),
    ('서울역으로 안 갈래', None, 'clarify'),
    ('서울역까지 말고 수원역으로 가는 길', None, 'supervisor'),
    ('서울역 또는 수원역 가는 길', None, 'supervisor'),
    ('서울역, 수원역까지 가는 길', None, 'supervisor'),
    ('수원역이나 서울역으로 가는 길', None, 'supervisor'),
    ('수원역이나서울역으로 가는 길', None, 'supervisor'),
    ('수원역도 서울역까지 가는 길', None, 'supervisor'),
    ('강남역에서 서울역까지', None, 'clarify'),
    ('강남역에서 서울역까지 가는 길', None, 'supervisor'),
    ('서울역으로 가는 길과 날씨 알려줘', None, 'clarify'),
    ('서울역까지 가는 길과 화장실 위치 알려줘', None, 'clarify'),
    ('서울역까지 가는 길하고 동행도 구해줘', None, 'clarify'),
    ('강남구 동행으로 어떻게 가?', None, 'clarify'),
    ('서울역으로 가는 길 알려줘. 누가 계속 쫓아와요!', None, 'emergency'),
    ('긴급해요. 서울역까지 가는 길', None, 'supervisor'),
])
def test_sentence_destination(message, destination, lane):
    original = AssistantRequest(request_id='sentence-destination', message=message)
    result = with_inferred_destination(original)
    assert classify_a06_message(result.message) == lane
    if destination is None:
        assert result is original
        if message == '이 축제 어떻게 가?':
            assert prepare_user_handoff(result.message, ConversationMemory()).intent == 'search'
        return
    assert result.context.destination.query == destination
    assert destination not in result.message and '목적지' in result.message
    assert prepare_user_handoff(result.message, ConversationMemory()).intent == 'route'


@pytest.mark.parametrize('context', [
    {'destination': {'query': '수원역'}}, {'route_request_id': 'rr_123456'},
])
def test_explicit_context_takes_precedence(context):
    original = AssistantRequest(request_id='sentence-destination', message='서울역으로 가는 길', context=context)
    assert with_inferred_destination(original) is original


def test_destination_matching_on_max_length_repetitions():
    messages = [(part * 500)[:500] for part in ('서울역으로 ', '축제 끝나고 ', '서울 ', '역', '가는 길 ')]
    messages.append('서울역까지' + ' ' * 490 + '안 갈래')
    requests = [AssistantRequest(request_id='long-destination', message=message) for message in messages]
    started = perf_counter()
    for _ in range(20):
        for request in requests:
            assert with_inferred_destination(request) is request
    assert perf_counter() - started < 1


def test_inferred_destination_is_only_in_accepted_response_and_replays(client, monkeypatch, caplog):
    monkeypatch.setenv('REDIS_URL', 'redis://localhost:56396/0')
    redis = FakeRedis()
    monkeypatch.setattr(Redis, 'from_url', lambda *_args, **_kwargs: redis)
    destination = '가온시청'
    body = {'request_id': 'inferred-destination-replay', 'message': f'{destination}으로 어떻게 가?'}
    response = client.post(QUERY, json=body)
    assert response.status_code == 202
    accepted = response.json()
    assert accepted['inferred_destination'] == destination
    assert destination not in accepted['status_url'] + accepted['events_url']
    key = destination_key(accepted['run_id'])
    assert json.loads(redis.values[key])['query'] == destination
    record = assistant_runs[accepted['run_id']]
    assert record.request.context.destination is None
    assert record.request.message == '목적지로 어떻게 가?'

    access = {'X-Run-Access-Token': accepted['run_access_token']}
    sse = client.get(accepted['events_url'], headers=access).text
    assert 'event: token' in sse and destination not in sse
    assert 'inferred_destination' not in sse
    completed = client.get(accepted['status_url'], headers=access).json()
    assert completed['route']['status'] == 'ready'
    assert completed['route_festival_id'] == 'fst_000001'
    assert 'inferred_destination' not in completed
    assert destination not in json.dumps(completed, ensure_ascii=False)
    assert destination not in caplog.text
    assert key not in redis.values
    assert client.post(QUERY, json=body).json() == accepted
    assert key not in redis.values

    explicit = client.post(QUERY, json={**body, 'request_id': 'explicit-destination',
                                       'context': {'destination': {'query': '수원역'}}})
    assert explicit.status_code == 202 and explicit.json()['inferred_destination'] is None
    ambiguous = client.post(QUERY, json={'request_id': 'unknown-destination', 'message': '숙소까지 가는 길'})
    assert ambiguous.status_code == 202 and ambiguous.json()['inferred_destination'] is None
