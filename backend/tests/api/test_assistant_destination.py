import json
import re
from time import perf_counter

import pytest
from redis import Redis

from agents.conversation_memory import ConversationMemory
from agents.user_handoff import classify_a06_message, departure_festival_name, prepare_user_handoff
from api.schemas.assistant import AssistantRequest
from api.mocks.store import assistant_runs
from api.services.assistant_destination import destination_key, with_inferred_destination

from .test_assistant_internal_route import FakeRedis, QUERY, RETURN_ROUTE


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
    ('부산 서면역으로 이동하는 경로', '부산 서면역', 'supervisor'),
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
    ('호텔에 어떻게 가?', None, None),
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
    ('서울역으로 안 갈래', None, None),
    ('서울역까지 말고 수원역으로 가는 길', None, 'supervisor'),
    ('서울역 또는 수원역 가는 길', None, 'supervisor'),
    ('서울역, 수원역까지 가는 길', None, 'supervisor'),
    ('수원역이나 서울역으로 가는 길', None, 'supervisor'),
    ('수원역이나서울역으로 가는 길', None, 'supervisor'),
    ('수원역도 서울역까지 가는 길', None, 'supervisor'),
    ('강남역에서 서울역까지', None, None),
    ('강남역에서 서울역까지 가는 길', None, 'supervisor'),
    ('서울역으로 가는 길과 날씨 알려줘', None, None),
    ('서울역까지 가는 길과 화장실 위치 알려줘', None, None),
    ('서울역까지 가는 길하고 동행도 구해줘', None, None),
    ('강남구 동행으로 어떻게 가?', None, None),
    ('서울역으로 가는 길 알려줘. 누가 계속 쫓아와요!', None, 'emergency'),
    ('긴급해요. 서울역까지 가는 길', None, 'supervisor'),
    ('세종로 가는 길', '세종로', 'supervisor'),
    ('종로 가는 길', '종로', 'supervisor'),
    ('종로로', '종로', 'supervisor'),
    ('대학로', '대학로', 'supervisor'),
    ('테헤란로', '테헤란로', 'supervisor'),
    ('을지로', '을지로', 'supervisor'),
    ('충무로', '충무로', 'supervisor'),
    ('충무로 가는 길', '충무로', 'supervisor'),
    ('퇴계로 가는 길', '퇴계로', 'supervisor'),
    ('을지로로', '을지로', 'supervisor'),
    ('을지로까지', '을지로', 'supervisor'),
    ('해운대로', '해운대', 'supervisor'),
    ('광화문대로', None, None),
    ('광화문대로 가는 길', None, 'supervisor'),
    ('광화문대로까지 가는 길', '광화문대로', 'supervisor'),
    ('서울역으로 돌아가고 싶어', '서울역', 'supervisor'),
    ('수원으로 돌아가는 길', '수원', 'supervisor'),
    ('내일 서울역으로 가려면 어떻게 해?', '서울역', 'supervisor'),
    ('친구랑 수원으로 가는 길', '수원', 'supervisor'),
    ('부모님이랑 막차로 해운대까지 가는 길', '해운대', 'supervisor'),
    ('밤에 안전하게 서울역으로 가는 길', None, None),
    ('서울로 가는 길', None, 'supervisor'),
    ('서울시로 가는 길', None, 'supervisor'),
    ('경기도까지 가는 길', None, 'supervisor'),
    ('부산광역시로 가는 길', None, 'supervisor'),
    ('입구로 가는 길', None, 'supervisor'),
    ('출구까지 어떻게 가?', None, None),
    ('정문으로 가는 길', None, 'supervisor'),
    ('매표소에 가는 길', None, 'supervisor'),
    ('우리 집까지 어떻게 가?', None, 'supervisor'),
    ('집으로 어떻게 가?', None, 'supervisor'),
])
def test_sentence_destination(message, destination, lane):
    original = AssistantRequest(request_id='sentence-destination', message=message)
    result = with_inferred_destination(original)
    actual_lane = classify_a06_message(result.message)
    if lane is None:
        assert actual_lane != 'supervisor'
    else:
        assert actual_lane == lane
    if destination is None:
        assert result is original
        if message == '이 축제 어떻게 가?':
            assert prepare_user_handoff(result.message, ConversationMemory()).intent == 'search'
        return
    assert result.context.destination.query == destination
    assert destination not in result.message and '목적지' in result.message
    assert prepare_user_handoff(result.message, ConversationMemory()).intent == 'route'


@pytest.mark.parametrize('route_id', [None, 'rr_123456'])
def test_explicit_destination_takes_precedence(route_id):
    context = {'destination': {'query': '수원역'}, 'route_request_id': route_id}
    original = AssistantRequest(request_id='sentence-destination', message='서울역으로 가는 길', context=context)
    assert with_inferred_destination(original) is original


def test_route_preference_survives_destination_redaction():
    original = AssistantRequest(request_id='sentence-destination', message='덜 붐비는 길로 서울역으로 가는 길 알려줘')
    result = with_inferred_destination(original)
    assert result.context.destination.query == '서울역'
    assert prepare_user_handoff(result.message, ConversationMemory()).route_preference == 'less_crowded'


@pytest.mark.parametrize(('message', 'departure'), [
    ('그럼 해운대 빛축제 끝나고 서울역으로 덜 붐비는 길로 가는 길 알려줘', '그럼 해운대 빛'),
    ('근데 해운대 빛축제 끝나고 서울역으로 덜 붐비는 길로 가는 길 알려줘', '근데 해운대 빛'),
    ('그럼, 해운대 빛축제 끝나고 서울역으로 덜 붐비는 길로 가는 길 알려줘', '해운대 빛'),
    ('근데, 해운대 빛축제 끝나고 서울역으로 덜 붐비는 길로 가는 길 알려줘', '해운대 빛'),
    ('근데 해운대 빛축제에서 덜 붐비는 길로 서울역까지 어떻게 가?', '해운대 빛'),
    ('덜 붐비는 길로 해운대 빛축제에서 서울역까지 어떻게 가?', '해운대 빛'),
])
def test_named_departure_keeps_route_preference(message, departure):
    result = with_inferred_destination(AssistantRequest(request_id='named-departure', message=message))

    assert result.context.destination is not None
    assert result.context.destination.query == '서울역'
    assert '서울역' not in result.message
    assert departure_festival_name(result.message) == departure
    assert classify_a06_message(result.message) == 'supervisor'
    intent = prepare_user_handoff(result.message, ConversationMemory(festival_id='fst_000001'))
    assert intent.intent == 'route'
    assert intent.route_preference == 'less_crowded'


# The station matcher on main searched inside questions already classified as return routes.
_MAIN_STATION = re.compile(
    r'(?<![가-힣0-9])([가-힣0-9]{1,28}역)(?:으)?로\s*(?:갈|가고|가려|가야|가요|가려고|가는|이동)'
)


@pytest.mark.parametrize('prefix', [
    '', '지금 ', '이제 ', '내일 ', '빨리 ', '혼자 ', '친구랑 ', '부모님이랑 ',
    '덜 붐비는 길로 ', '막차로 ', '버스로 ', '축제 끝나고 ', '그리고 ', '제 경우에는, ', '궁금한 게 있는데요. ',
])
@pytest.mark.parametrize('station', ['서울역', '용산역', '수원역'])
@pytest.mark.parametrize('ending', [
    '가는 길 알려줘', '갈 때 귀가 경로 알려줘', '가고 싶은데 귀가 경로 알려줘',
    '가려면 귀가 경로를 어떻게 찾아?', '가야 하는데 귀가 경로 부탁해',
    '가요. 귀가 경로 알려주세요', '가려고 하는데 귀가 경로 알려줘', '이동하는 경로도 알려줘',
])
def test_matches_main_station_questions(prefix, station, ending):
    message = f'{prefix}{station}으로 {ending}'
    assert [match[1] for match in _MAIN_STATION.finditer(message)] == [station]
    assert classify_a06_message(message) == 'supervisor'
    assert prepare_user_handoff(message, ConversationMemory()).intent == 'route'
    result = with_inferred_destination(AssistantRequest(request_id='compare-main-station', message=message))
    assert result.context.destination.query == station
    assert station not in result.message
    assert prepare_user_handoff(result.message, ConversationMemory()).intent == 'route'


@pytest.mark.parametrize('message', [
    '강남역에서 서울역으로 가는 길 알려줘', '부산부터 서울역으로 가는 길 알려줘',
    '홍대 말고 서울역으로 가는 길 알려줘', '서울역으로 가는 길은 안 갈래',
    '서울역으로 가고 싶지 않아. 귀가 경로 알려줘', '홍대까지 또는 서울역으로 가는 길 알려줘',
    '용산역이나 서울역으로 가는 길 알려줘', '홍대까지, 서울역으로 가는 길 알려줘',
    '홍대, 서울역으로 가는 길 알려줘',
])
def test_main_station_exceptions_are_not_inferred(message):
    assert len(list(_MAIN_STATION.finditer(message))) == 1
    assert classify_a06_message(message) == 'supervisor'
    assert prepare_user_handoff(message, ConversationMemory()).intent == 'route'
    original = AssistantRequest(request_id='compare-main-station', message=message)
    assert with_inferred_destination(original) is original


def test_destination_matching_on_max_length_repetitions():
    messages = [(part * 500)[:500] for part in ('서울역으로 ', '축제 끝나고 ', '서울 ', '역', '가는 길 ')]
    messages.extend(['서울역까지' + ' ' * 490 + '안 갈래', '지금 ' * 162 + '아까 경로 다시 알려줘'])
    requests = [AssistantRequest(request_id='long-destination', message=message.ljust(500)) for message in messages]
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


def test_new_sentence_destination_does_not_adopt_a_route_from_a_screen_token(client, monkeypatch):
    redis = FakeRedis()
    monkeypatch.setenv('REDIS_URL', 'redis://localhost:56396/0')
    monkeypatch.setattr(Redis, 'from_url', lambda *_args, **_kwargs: redis)
    old = client.post(RETURN_ROUTE, json={
        'request_id': 'screen-old-route', 'festival_id': 'fst_000001', 'destination': {'query': '서울역'},
    }).json()
    headers = {'X-Route-Access-Token': old['route_access_token']}
    body = {'request_id': 'new-sentence-route', 'message': '용산역으로 가는 길',
            'context': {'route_request_id': old['route_request_id']}}
    submission = client.post(QUERY, json=body, headers=headers)
    assert submission.status_code == 202
    accepted = submission.json()
    assert accepted['inferred_destination'] == '용산역'
    assert assistant_runs[accepted['run_id']].request.context.route_request_id is None
    assert client.post(QUERY, json=body, headers=headers).json() == accepted
    assert client.post(QUERY, json={**body, 'context': {}}, headers=headers).status_code == 409

    access = {'X-Run-Access-Token': accepted['run_access_token']}
    client.get(accepted['status_url'], headers=access)
    completed = client.get(accepted['status_url'], headers=access).json()
    assert completed['route']['status'] == 'ready'
    assert completed['route_request_id'] != old['route_request_id']
    assert completed['route_access_token'] and completed['route_access_token'] != old['route_access_token']

    followup = {**body, 'request_id': 'old-screen-route-followup', 'message': '아까 경로 다시 알려줘'}
    assert client.post(QUERY, json=followup).status_code == 403
    status = client.post(QUERY, json=followup, headers=headers).json()
    assert status['inferred_destination'] is None
    assert assistant_runs[status['run_id']].request.context.route_request_id == old['route_request_id']
