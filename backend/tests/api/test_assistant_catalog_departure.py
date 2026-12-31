import asyncio
import json
import logging
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

import pytest
from redis import Redis

from agents.festival_agent import _exact_search_selection
from agents.user_handoff import departure_festival_name
from api.jobs import assistant_queue
from api.jobs.assistant_queue import Claim, PostgresAssistantQueue
from api.jobs.assistant_runner import ScopedSupervisorRunner
from api.mocks.admin_festivals import mock_festival_store
from api.mocks.store import assistant_runs, festivals, route_requests
from api.repositories import assistant as assistant_repository
from api.repositories.route_store import TOKEN_TTL
from api.routers.assistant import chatbot
from api.schemas.assistant import AssistantRequest
from api.services import assistant_destination, assistant_internal, festival_lookup, festival_store

from .test_assistant_internal_route import (
    FakeRedis, QUERY, RETURN_ROUTE, TEST_ASSISTANT_SECRET, TEST_INTERNAL_TOKEN, _internal_headers,
)
from .test_festivals_recent_postgres import recent_database  # noqa: F401
from .test_my_account import register_and_login


FESTIVAL_NAMES = [
    "무안겨울숭어축제",
    "감악산 해맞이 행사",
    "비건·할랄뷰티페어",
    "상주곶감축제",
    "남산봉수의식 등 전통문화행사",
    "서울 왕궁수문장 교대의식",
    "서울라이트 광화문",
    "서천 마량진항 해넘이 해돋이 행사",
    "수성빛예술제",
    "《2026 ARKO LEAP》",
    "양평빙송어축제",
    "얼음나라화천 산천어축제",
    "여수향일암일출제",
    "영동곶감축제",
    "온천천 빛축제",
    "왕가의 산책",
    "장승포 신년해맞이 행사",
    "간절곶 해맞이",
    "도민화합 새해맞이 타종식",
    "제천빨간오뎅축제",
    "광진구 아차산 새해맞이 축제",
    "광화문 마켓",
    "철원 한탄강 얼음트레킹 축제",
    "코믹월드 341 일산",
    "평창송어축제",
    "포천백운계곡 동장군축제",
    "함평 겨울빛축제",
    "해운대 빛축제",
    "겨울공주 군밤축제",
    "광복로 겨울빛 트리축제",
    "고령 대가야축제",
    "2026 럭키칠곡 크리스마스 마켓",
    "2026 서울거리공연 구석구석라이브",
    "2026 섬 방문의 해",
    "광안리 M(Marvelous) 드론 × 레이저쇼",
    "국악공연 진연",
    "문화가 흐르는 서울광장",
    "대관령눈꽃축제",
    "서울라이트 DDP 겨울",
    "운정호수공원 불꽃축제",
    "청계천의 빛",
    "페인터즈",
    "팔색찬란",
    "2027 ACE Fair",
    "2027 선양 맨몸마라톤",
    "2026 숭례문 파수의식",
    "2027 코리아그랜드세일",
    "DDP 건축투어",
    "20세기 사진 거장전 - 빛, 시간을 멈추다",
    "MATERIALISM｜비야케 잉겔스 그룹 기획 전시",
]
QUESTIONS = [
    "{}에서 잠실역까지 가는 길 알려줘",
    "{}에서 잠실역까지 가는 법 알려줘",
    "{}에서 잠실역 가는 법",
    "{}에서 잠실역까지 어떻게 가?",
    "{} 끝나고 잠실역 가는 길 알려줘",
    "{} 축제에서 잠실역까지 가는 법 알려줘",
]


@pytest.fixture
def catalog(monkeypatch):
    rows = [(f"fst_{index:06}", name) for index, name in enumerate(FESTIVAL_NAMES, 101)]
    rows += [
        ("fst_000151", "강원한우데이"), ("fst_000152", "바다"),
        ("fst_000153", "바다에서 만난 빛"), ("fst_000155", "바다에서"),
    ]
    sample = festivals["fst_000001"]
    for festival_id in tuple(festivals):
        if festival_id != sample.festival_id:
            monkeypatch.delitem(festivals, festival_id)
    for festival_id, name in rows:
        monkeypatch.setitem(festivals, festival_id, sample.model_copy(update={"festival_id": festival_id, "name": name}))
    lookup = AsyncMock(wraps=festival_lookup.public_festival_names)
    monkeypatch.setattr(festival_lookup, "public_festival_names", lookup)
    return {name: festival_id for festival_id, name in rows}, lookup


@pytest.fixture
def queued(monkeypatch):
    queue = Mock(spec=PostgresAssistantQueue)
    queue.enqueue.return_value = {"run_id": "run_123456"}
    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setattr(chatbot, "queue", queue)
    return queue.enqueue


def _submit(client, message, **fields):
    body = {"request_id": "catalog-departure-test", "message": message, **fields}
    response = client.post(QUERY, json=body)
    assert response.status_code == 202, response.json()
    return response.json()


def _queued_destination(client, catalog, queued, name, message, destination):
    ids, lookup = catalog
    body = _submit(client, message, context={"festival_id": "fst_000001"})
    queued.assert_called_once()
    command, submitted, _ = queued.call_args.args
    assert submitted["message"] == message
    assert body["inferred_destination"] == destination
    assert command.context.destination.query == destination
    assert destination not in command.message
    baseline = assistant_destination.with_inferred_destination(AssistantRequest.model_validate(submitted))
    departure = departure_festival_name(baseline.message)
    if baseline.context.destination and departure:
        lookup.assert_not_awaited()
        assert command == baseline
        # Existing named departures are resolved in the worker.
        candidates = [{"name": item, "festival_id": festival_id} for item, festival_id in ids.items()]
        assert _exact_search_selection({"q": departure}, candidates) == ids[name]
    else:
        lookup.assert_awaited_once()
        assert command.context.festival_id == ids[name]
        assert departure_festival_name(command.message) is None


@pytest.mark.parametrize("name", FESTIVAL_NAMES)
@pytest.mark.parametrize("question", QUESTIONS)
def test_catalog_departure_sentence_matrix(client, catalog, queued, name, question):
    _queued_destination(client, catalog, queued, name, question.format(name), "잠실역")


@pytest.mark.parametrize(("name", "message", "destination"), [
    ("청계천의 빛", "청계천의 빛에서 잠실역까지 가는 법 알려줘", "잠실역"),
    ("청계천의 빛", "청계천의 빛에서 잠실역까지 가는 길 알려줘", "잠실역"),
    ("청계천의 빛", "청계천의 빛에서 잠실역 가는 길 알려줘", "잠실역"),
    ("청계천의 빛", "청계천의 빛 축제에서 잠실역 가는 길 알려줘", "잠실역"),
    ("페인터즈", "페인터즈에서 중곡역 가는 법", "중곡역"),
    ("페인터즈", "페인터즈 축제에서 중곡역 가는 길", "중곡역"),
    ("청계천의 빛", "나 지금 청계천의 빛 끝나고 잠실역 가는 길", "잠실역"),
    ("페인터즈", "친구랑 페인터즈 보고 나서 잠실역 가는 길", "잠실역"),
    ("감악산 해맞이 행사", "나 지금 감악산 해맞이 행사 끝나고 잠실역 가는 길", "잠실역"),
    ("페인터즈", "그럼 페인터즈에서 중곡역 가는 법", "중곡역"),
    ("청계천의 빛", "친구랑 청계천의 빛에서 잠실역 가는 길", "잠실역"),
    ("페인터즈", "그럼 지금 페인터즈 끝나고 중곡역까지 어떻게 가?", "중곡역"),
    ("청계천의 빛", "그럼 근데 나 지금 청계천의빛에서 잠실역까지 어떻게 가?", "잠실역"),
    ("간절곶 해맞이", "간절곶 해맞이가 끝나고 잠실역 가는 길", "잠실역"),
    ("강원한우데이", "강원한우데이 끝나고 잠실역 가는 길", "잠실역"),
    ("강원한우데이", "강원한우데이 이후 잠실역 가는 길", "잠실역"),
    ("강원한우데이", "강원한우데이 페스티벌 보고 나서 잠실역 가는 길", "잠실역"),
    ("바다에서 만난 빛", "바다에서 만난 빛에서 잠실역 가는 길", "잠실역"),
    ("바다에서", "바다에서 끝나고 잠실역 가는 길", "잠실역"),
    ("《2026 ARKO LEAP》", "2026 arko-leap 페스티벌에서 잠실역까지 어떻게 가?", "잠실역"),
])
def test_catalog_departure_reported_and_edge_sentences(client, catalog, queued, name, message, destination):
    _queued_destination(client, catalog, queued, name, message, destination)


@pytest.mark.parametrize("modifier", ["나", "지금", "친구랑", "그럼", "근데", "아 그리고", "지하철로", "그럼 지금"])
@pytest.mark.parametrize("ending", ["에서", " 끝나고", " 보고 나서"])
def test_catalog_departure_with_followup_modifiers(client, catalog, queued, modifier, ending):
    name = "페인터즈"
    message = f"{modifier} {name}{ending} 중곡역까지 어떻게 가?"
    _queued_destination(client, catalog, queued, name, message, "중곡역")


@pytest.mark.parametrize(("message", "lookup_count"), [
    ("강남역에서 잠실역까지 가는 길", 1),
    ("서울에서 부산까지 가는 길", 1),
    ("우리집에서 잠실역까지 가는 길", 1),
    ("청계천에 빛에서 잠실역까지 가는 길", 1),
    ("청계천의 빛에서 뭐 해?", 0),
    ("청계천의 빛에서 화장실 어디야?", 0),
    ("청계천의 빛에서 잠실역까지", 0),
    ("청계천의 빛에서 119 불러줘. 잠실역까지 가는 길", 0),
    ("청계천의 빛에서 날씨도 알려주고 잠실역까지 가는 길", 0),
    ("청계천의 빛에서 동행 구하고 잠실역까지 가는 길", 0),
    ("청계천의 빛에서 신고하고 잠실역까지 가는 길", 0),
    ("청계천의 빛에서 강남역에서 잠실역까지 가는 길", 1),
    ("강남역에서 청계천의 빛에서 잠실역까지 가는 길", 1),
    ("청계천의 빛에서 페인터즈 끝나고 잠실역으로 가는 길", 1),
    ("청계천의 빛에서 여기서 잠실역으로 가는 길", 1),
    ("전에 청계천의 빛에서 잠실역까지 가는 길", 1),
])
def test_catalog_departure_keeps_other_questions(client, catalog, queued, message, lookup_count):
    assert _submit(client, message)["inferred_destination"] is None
    command, _, _ = queued.call_args.args
    assert command.message == message
    assert command.context.festival_id is None
    assert catalog[1].await_count == lookup_count


@pytest.mark.parametrize("condition", ["duplicate", "hidden", "explicit"])
def test_catalog_departure_leaves_unusable_or_unneeded_lookup_unchanged(client, catalog, queued, condition):
    ids, lookup = catalog
    name = "청계천의 빛"
    festival_id = ids[name]
    context = {"festival_id": "fst_000001"}
    if condition == "duplicate":
        festivals["fst_000154"] = festivals[festival_id].model_copy(update={
            "festival_id": "fst_000154", "name": "청계천의·빛 축제",
        })
        name += " 축제!"
    elif condition == "hidden":
        mock_festival_store._festivals[festival_id] = {"source": "admin", "published_at": None}
        mock_festival_store._apply_changes(festival_id, {"review_status": "hidden"})
    else:
        context["destination"] = {"query": "수원역"}

    message = f"{name}에서 잠실역까지 어떻게 가?"
    assert _submit(client, message, context=context)["inferred_destination"] is None
    command, submitted, _ = queued.call_args.args
    assert command == AssistantRequest.model_validate(submitted)
    assert lookup.await_count == (0 if condition == "explicit" else 1)


def test_catalog_lookup_failure_logs_only_error_type(client, catalog, queued, caplog):
    name = "청계천의 빛"
    message = f"{name}에서 잠실역까지 어떻게 가?"
    connection_details = "test connection details"
    lookup = catalog[1]
    lookup.side_effect = RuntimeError(f"{message} {connection_details}")

    assert _submit(client, message)["inferred_destination"] is None
    command, submitted, _ = queued.call_args.args
    assert command == AssistantRequest.model_validate(submitted)
    lookup.assert_awaited_once()
    [warning] = [record for record in caplog.records if record.name == assistant_destination.__name__]
    assert warning.levelno == logging.WARNING
    assert warning.args == ("RuntimeError",)
    assert warning.exc_info is None
    assert all(value not in caplog.text for value in (message, name, "잠실역", connection_details))


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setenv("REDIS_URL", "redis://test")
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: fake)
    return fake


def test_catalog_departure_replay_without_previous_route_access(client, catalog, redis, caplog):
    old_route = client.post(RETURN_ROUTE, json={
        "request_id": "previous-route-test", "festival_id": "fst_000001", "destination": {"query": "서울역"},
    })
    assert old_route.status_code in (200, 202)
    old_route = old_route.json()
    body = {
        "request_id": "new-catalog-route", "message": "청계천의 빛에서 잠실역까지 어떻게 가?",
        "context": {"festival_id": "fst_000001", "route_request_id": old_route["route_request_id"]},
    }
    response = client.post(QUERY, json=body)
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["inferred_destination"] == "잠실역"
    run_id = accepted["run_id"]
    saved = assistant_runs[run_id].request
    assert saved.context.route_request_id is None
    assert saved.context.festival_id == catalog[0]["청계천의 빛"]
    assert saved.context.destination is None and "잠실역" not in saved.message
    assert json.loads(redis.values[assistant_destination.destination_key(run_id)]) == {
        "type": "place", "query": "잠실역",
    }
    assert client.post(QUERY, json=body).json() == accepted
    assert client.post(QUERY, json={**body, "message": "청계천의 빛에서 서울역 가는 길"}).status_code == 409
    assert "잠실역" not in caplog.text and "청계천의 빛" not in caplog.text


@pytest.mark.parametrize("signed_in", [False, True], ids=["anonymous", "member"])
@pytest.mark.parametrize(("name", "question", "destination"), [
    ("페인터즈", "페인터즈에서 중곡역 가는 법", "중곡역"),
    ("감악산 해맞이 행사", "감악산 해맞이 행사 끝나고 잠실역 가는 길", "잠실역"),
])
def test_catalog_departure_ignores_expired_route_in_same_conversation(
    client, catalog, redis, monkeypatch, signed_in, name, question, destination,
):
    monkeypatch.setenv(assistant_internal.INTERNAL_TOKEN_ENV, TEST_INTERNAL_TOKEN)
    headers = register_and_login(client, "RouteMember")[0] if signed_in else {}
    origin_response = client.post(QUERY, headers=headers, json={
        "request_id": "expired-route-origin", "message": "귀가 경로 알려줘",
    })
    assert origin_response.status_code == 202
    origin = origin_response.json()
    conversation_id = origin["conversation_id"]
    if not signed_in:
        headers["X-Run-Access-Token"] = origin["run_access_token"]
    assert client.get(origin["status_url"], headers=headers).json()["run_status"] == "running"
    route = client.post(RETURN_ROUTE, headers=_internal_headers(origin["run_id"], conversation_id), json={
        "request_id": "expired-route-test", "festival_id": "fst_000001", "destination": {"query": "서울역"},
    })
    assert route.status_code in (200, 202)
    route_id = route.json()["route_request_id"]
    route_requests[route_id].submitted_at -= TOKEN_TTL + timedelta(seconds=1)

    body = {"conversation_id": conversation_id, "context": {
        "festival_id": "fst_000001", "route_request_id": route_id,
    }}
    reuse = client.post(QUERY, headers=headers, json={
        **body, "request_id": "reuse-expired-route", "message": "아까 경로 알려줘",
    })
    assert reuse.status_code == 401

    response = client.post(QUERY, headers=headers, json={
        **body, "request_id": "new-route-after-expiry", "message": question,
    })
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["conversation_id"] == conversation_id
    assert accepted["inferred_destination"] == destination
    assert route_id not in response.text
    saved = assistant_runs[accepted["run_id"]].request
    assert saved.context.route_request_id is None
    assert saved.context.festival_id == catalog[0][name]


def test_catalog_departure_rejects_another_users_conversation(client, catalog, redis):
    owner, _, _ = register_and_login(client, "CatalogOwner")
    other, _, _ = register_and_login(client, "CatalogOther")
    origin = client.post(QUERY, headers=owner, json={
        "request_id": "catalog-owner-conversation", "message": "귀가 경로 알려줘",
    })
    assert origin.status_code == 202

    rejected = client.post(QUERY, headers=other, json={
        "request_id": "catalog-other-conversation", "message": "페인터즈에서 중곡역 가는 법",
        "conversation_id": origin.json()["conversation_id"], "context": {"route_request_id": "rr_123456"},
    })
    assert rejected.status_code == 403
    assert rejected.json()["error"]["code"] == "FORBIDDEN"
    catalog[1].assert_awaited_once()
    assert len(assistant_runs) == 1


@pytest.mark.parametrize("message", [
    "청계천의 빛에서 잠실역까지 가는 법 알려줘",
    "나 지금 청계천의 빛 끝나고 잠실역 가는 길",
], ids=["from", "after-with-modifiers"])
def test_catalog_departure_worker_requests_return_from_matched_festival(client, catalog, redis, monkeypatch, message):
    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", TEST_ASSISTANT_SECRET)
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_TOKEN", "catalog-worker-test-token")
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    db = Mock()
    db.execute.return_value.mappings.return_value.one_or_none.return_value = None
    db.execute.return_value.scalar_one_or_none.return_value = "inserted"
    monkeypatch.setattr(assistant_repository, "transaction", lambda: nullcontext(db))
    monkeypatch.setattr(assistant_queue, "transaction", lambda: nullcontext(db))

    context = {"festival_id": "fst_000001", "route_request_id": "rr_123456"}
    verify = Mock()
    monkeypatch.setattr(assistant_repository, "_verify_route_context", verify)
    accepted = _submit(client, message, context=context)
    verify.assert_not_called()
    saved = db.execute.call_args.args[1]
    execution_context = json.loads(saved["context"])
    festival_id = catalog[0]["청계천의 빛"]
    assert execution_context["festival_id"] == festival_id and execution_context["route_request_id"] is None
    assert "destination" not in execution_context and "잠실역" not in saved["message"]
    db.execute.return_value.mappings.return_value.one_or_none.return_value = {
        **saved, "execution_context": execution_context,
    }
    db.execute.return_value.mappings.return_value.all.return_value = []
    job = PostgresAssistantQueue().load(Claim(accepted["run_id"], 1, 30))
    assert job.query.context.destination.query == "잠실역"

    def route_api(request, _timeout):
        assert request.get_method() == "POST"
        assert urlsplit(request.full_url).path == RETURN_ROUTE
        body = json.loads(request.data)
        assert body["festival_id"] == festival_id
        assert body["destination"]["query"] == "잠실역"
        return 202, {}, {"route_request_id": "rr_234567", "route_status": "queued"}

    transport = Mock(side_effect=route_api)
    runner = ScopedSupervisorRunner(Mock(), transport=transport)
    assert runner.run(job, Mock()).route_request_id == "rr_234567"
    transport.assert_called_once()
    assert departure_festival_name(job.query.message) is None


@pytest.mark.db
def test_catalog_departure_names_use_public_user_session(recent_database):
    prefix, _, sessions = recent_database
    names = dict(asyncio.run(festival_store.public_festival_names()))
    # Public search keeps cancelled/ended records unless the caller filters by status.
    assert {item: name for item, name in names.items() if item.startswith(prefix)} == {
        prefix + suffix: prefix + suffix for suffix in ("10", "20", "30", "40", "50")
    }
    assert sessions == [("noldaga_app", True, None, "read committed")]
