import asyncio
import json
import time
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api.jobs import assistant_queue, assistant_runner, assistant_worker
from api.jobs.assistant_queue import Claim
from api.jobs.assistant_runner import AgentResult, RunInput, get_runner, is_transient
from api.mocks import store as mock_store
from api.realtime import job_events
from api.repositories import assistant as assistant_repository
from api.schemas.assistant import AssistantRequest
from api.services import assistant

QUERY = "/api/v1/assistant/query"


def submit(client, **body):
    return client.post(QUERY, json={"request_id": f"test-{uuid4()}", "message": "축제 안내", **body})


def run_headers(run):
    return {"X-Run-Access-Token": run["run_access_token"]}


def test_mock_sse_authorizes_before_streaming_and_closes(client):
    run = submit(client).json()
    assert client.get(run["events_url"]).status_code == 401
    assert client.get(run["events_url"], headers={"X-Run-Access-Token": "other"}).status_code == 403
    response = client.get(run["events_url"], headers=run_headers(run))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "private, no-store"
    assert "event: step" in response.text
    assert "event: token" in response.text
    assert response.text.endswith('event: done\ndata: {"type": "done"}\n\n')
    completed = client.get(run["events_url"], headers=run_headers(run))
    assert completed.text == 'event: done\ndata: {"type": "done"}\n\n'

    failed = submit(client, message="실패").json()
    response = client.get(failed["events_url"], headers=run_headers(failed))
    assert response.status_code == 200
    assert response.text.endswith('event: failed\ndata: {"type": "failed", "code": "AI_AGENT_FAILED"}\n\n')


def test_anonymous_continuation_and_replay_require_ownership(client, monkeypatch):
    body = {"request_id": "owner-001", "message": "질문"}
    run = client.post(QUERY, json=body).json()
    with TestClient(client.app) as outsider:
        assert outsider.post(QUERY, json=body).status_code == 403
        assert submit(outsider, conversation_id=run["conversation_id"]).status_code == 403
        assert outsider.post(QUERY, json=body, headers=run_headers(run)).json() == run
    assert submit(client, conversation_id=run["conversation_id"]).status_code == 403
    assert submit(client, context={"route_request_id": "rr_zzzzzz"}).status_code == 403
    created_at = assistant.now()
    monkeypatch.setattr(assistant, "now", lambda: created_at + timedelta(minutes=11))
    assert client.get(run["status_url"], headers=run_headers(run)).status_code == 401
    assert client.get(run["events_url"], headers=run_headers(run)).status_code == 401


def test_submission_rate_limit_and_db_registration_failure(client, monkeypatch):
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_PER_MIN", "2")
    assert submit(client).status_code == 202
    assert submit(client).status_code == 202
    limited = submit(client)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    assert int(limited.headers["Retry-After"]) > 0
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_PER_MIN", "10")
    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.delenv("ASSISTANT_TOKEN_SECRET", raising=False)
    unavailable = submit(client)
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "AI_AGENT_FAILED"
    assert "X-Mock" not in unavailable.headers


def test_question_and_header_values_are_absent_from_logs(client, caplog):
    private = "010-1234-5678, 서울특별시 중구 세종대로 110, user@example.test"
    with caplog.at_level("INFO", logger="uvicorn.error.api_requests"):
        response = client.post(QUERY, headers={"X-Request-ID": private[-42:].encode("utf-8").hex()[:64]},
                               json={"request_id": "privacy-001", "message": private})
        run = response.json()
        result = client.get(run["events_url"], headers=run_headers(run))
    assert result.status_code == 200
    assert private not in caplog.text
    assert "광화문 겨울빛 축제" not in caplog.text
    assert response.headers["X-Request-ID"] not in caplog.text
    assert run["run_access_token"] not in caplog.text
    assert assistant.mask_private_text(private) == "[연락처], [주소], [연락처]"


@pytest.mark.parametrize(
    ("flag", "expected"),
    [(None, "festival"), ("false", "festival"), ("invalid", "festival"), ("true", "supervisor")],
)
def test_worker_child_selects_runner(monkeypatch, flag, expected):
    if flag is None:
        monkeypatch.delenv("ASSISTANT_SUPERVISOR_ENABLED", raising=False)
    else:
        monkeypatch.setenv("ASSISTANT_SUPERVISOR_ENABLED", flag)

    claim = SimpleNamespace(seconds_left=5)
    job = object()
    steps = []
    queue = SimpleNamespace(load=lambda _: job, step=lambda _, node: steps.append(node))
    monkeypatch.setattr(assistant_worker, "PostgresAssistantQueue", lambda: queue)
    monkeypatch.setattr(assistant_worker.signal, "alarm", lambda _: None, raising=False)
    monkeypatch.setattr(assistant_worker.logging, "disable", lambda _: None)

    def runner(name):
        def run(received, step):
            assert received is job
            step(name)
            return AgentResult(answer=name)

        return SimpleNamespace(run=run)

    monkeypatch.setattr(assistant_worker, "get_runner", lambda: runner("festival"))
    monkeypatch.setattr(assistant_worker, "get_supervisor_runner", lambda: runner("supervisor"))
    receiver, sender = assistant_worker.multiprocessing.Pipe(duplex=False)
    with receiver, sender:
        assistant_worker._child(sender, claim)
        result, retry = receiver.recv()

    assert result.answer == expected
    assert retry is False
    assert steps == [expected]


@pytest.mark.parametrize(("value", "expected"), [
    pytest.param("900101-1000000", "[주민번호]", id="hyphen"),
    pytest.param("900131 2000000", "[주민번호]", id="space"),
    pytest.param("9012013000000", "[주민번호]", id="no-separator"),
    pytest.param("900101-5000000", "[주민번호]", id="foreign-id"),
    pytest.param("901231-8000000", "[주민번호]", id="foreign-id-upper-bound"),
    pytest.param("900101-1******", "[주민번호]", id="masked-suffix"),
    pytest.param("900101-1000***", "[주민번호]", id="partially-masked-suffix"),
    pytest.param("010-1234-5678", "[연락처]", id="mobile"),
    pytest.param("02-123-4567", "[연락처]", id="landline"),
    pytest.param("2026-12-14", "2026-12-14", id="date"),
    pytest.param("fst_000123", "fst_000123", id="numeric-festival-id"),
    pytest.param("fst_01ARZ3NDEKTSV4RRFFQ69G5FAV", "fst_01ARZ3NDEKTSV4RRFFQ69G5FAV", id="festival-ulid"),
    pytest.param("rr_01ARZ3NDEKTSV4RRFFQ69G5FAV", "rr_01ARZ3NDEKTSV4RRFFQ69G5FAV", id="route-ulid"),
    pytest.param("1,234,567원", "1,234,567원", id="amount"),
    pytest.param("900101100000", "900101100000", id="short-number"),
    pytest.param("1900101-1000000", "1900101-1000000", id="preceding-digit"),
    pytest.param("900101-10000000", "900101-10000000", id="following-digit"),
    pytest.param("900001-1000000", "900001-1000000", id="month-too-low"),
    pytest.param("901301-1000000", "901301-1000000", id="month-too-high"),
    pytest.param("900100-1000000", "900100-1000000", id="day-too-low"),
    pytest.param("900132-1000000", "900132-1000000", id="day-too-high"),
    pytest.param("900101-0000000", "900101-0000000", id="suffix-start-too-low"),
    pytest.param("900101-9000000", "900101-9000000", id="suffix-start-too-high"),
])
def test_mask_resident_registration_numbers(value, expected):
    assert assistant.mask_private_text(value) == expected


@pytest.mark.parametrize("value", [
    "곧바로 119에 신고하세요", "바로 119", "곧바로 112", "즉시로 119", "전화로 1330",
    "전화로 1339", "바로 110", "곧바로 120", "역에서 도보로 10분", "버스로 30분",
    "거리 500m", "우리 2명", "이동 10분", "활동 3가지", "앞으로 3일", "새로 2곳",
    "그대로 2번 출구로", "종로3가역", "종로 3가역", "을지로 4가역", "종로5가역",
    "어려우면 곧바로 119에 신고하세요", "문자로 112에 신고하세요", "번호로 120에 문의하세요",
    "급하면 도보로 10분 이내", "공공누리 1유형 확인", "중구 종로3가역에서 내리세요",
    "가려면 그대로 2번 출구로 나가세요",
    "핸드폰으로 119에", "휴대전화로 119에", "앱으로 112에", "별도로 119에",
    "그대로 119에", "우선적으로 119에", "도보로 10~15분", "앞으로 2주", "버스로 3정거장",
    "최대로 100%", "거리 1.2km", "별도로 2천원", "활동 5종", "자리 200석",
    "차례로 1, 2, 3번", "위로 3층", "실내로 2층", "종로3가 역", "전화로 02-120",
    "마을버스로 4정거장", "먹거리 5종", "즐길거리 3종", "운동 2종",
    "혹시 핸드폰으로 119에 전화할 수 있나요?",
    "의식을 잃었다면 곧바로 119에 신고하세요", "다시 전화로 112에 신고하세요",
    "잠실로 6시에 가요", "주말로 2일간", "참고로 1월 1일은 휴무", "현재로 12명",
    "올해로 25회", "올해로 10주년", "순서로 2번째", "공항철도로 50분", "출구로 100m쯤",
    "산책길 2km", "둘레길 3코스", "차례대로 1번부터",
    "영상통화로 119에 연결", "안전신문고로 110에 문의",
    "아이가 쓰러지면 곧바로 119에 신고하세요", "증상이 계속되면 바로 119",
    "불이 나면 곧바로 119", "보이면 즉시로 119", "혼자서도 바로 119",
    "동시에 전화로 119", "잠시 뒤 휴대전화로 119", "도착하면 이동 10분", "다시 활동 5종",
    "수원시 앞으로 12", "무안읍 새로 12",
    "명동 2번 출구", "을지로 4번 출구", "혜화동 1번 출구", "명동 1박 2일",
    "종로 119안전센터", "안내데스크로 1330", "관광통역안내로 1330", "소방서로 119", "경찰서로 112",
    "다음 경로 3번을 고르세요", "경로 1을 추천해요", "자동차 경로 2", "경로 3번 상태 다시 확인해줘",
])
def test_address_mask_preserves_significant_text(value):
    assert assistant.mask_private_text(value) == value


@pytest.mark.parametrize("unit", [
    "분", "시간", "시", "일", "월", "년", "명", "인", "곳", "개", "번", "번째", "회", "대",
    "원", "만원", "m", "km", "미터", "가지", "살", "세", "점", "등", "호선", "번 출구",
])
def test_address_mask_preserves_numbers_with_units(unit):
    value = f"앞으로 3{unit}"
    assert assistant.mask_private_text(value) == value


@pytest.mark.parametrize(("value", "expected"), [
    ("서울특별시 중구 세종대로 110", "[주소]"),
    ("세종대로 110에서 출발", "[주소]에서 출발"),
    ("퇴계로34길 28", "[주소]"),
    ("무안군 무안읍 무안로 123", "[주소]"),
    ("종로 119에 살아요", "[주소]에 살아요"),
    ("종로 119", "[주소]"),
    ("테헤란로 112", "[주소]"),
    ("역삼동 823-1번지 101동 1203호", "[주소]"),
    ("가락동 12-3", "[주소]"),
    ("신흥리 45", "[주소]"),
    ("올림픽로 300 5층", "[주소]"),
    ("세종대로 110 10층", "[주소]"),
    ("강남대로 10길 5", "[주소]"),
    ("종로3가 12-5", "[주소]"),
    ("남대문로 5가 541", "[주소]"),
    ("중구 남대문로 5가 541", "[주소]"),
    ("강남구 활동 5번지", "[주소]"),
    ("이동 12-3", "[주소]"),
    ("제주시 이동 5-1", "[주소]"),
    ("젊음의거리 120", "[주소]"),
    ("강남구 역삼로 10번지", "[주소]"),
    ("강원도 평창군 대관령면 송천길 5", "[주소]"),
    ("화천군 화천읍 산천어길 137", "[주소]"),
    ("중구 퇴계로 100번길 5", "[주소]"),
    ("중구 퇴계로 10번", "[주소]번"),
    ("세종로 1시청", "[주소]시청"),
    ("중구 세종로 1시", "[주소]시"),
    ("테헤란로 10번", "[주소]번"),
    # 경로로 끝나는 실제 도로명은 계속 가린다.
    ("동대문구 휘경로 71", "[주소]"),
    ("서경로 94-1", "[주소]"),
    ("환경로 42", "[주소]"),
])
def test_address_mask_still_hides_address(value, expected):
    assert assistant.mask_private_text(value) == expected


def test_station_name_survives_question_storage_and_queue_load(monkeypatch):
    command = AssistantRequest(request_id="station-test", message="종로3가역으로 가고 싶어요")
    db = Mock()
    db.execute.return_value.mappings.return_value.one_or_none.return_value = None
    db.execute.return_value.scalar_one_or_none.return_value = "inserted"
    monkeypatch.setattr(assistant_repository, "transaction", lambda: nullcontext(db))
    monkeypatch.setenv("ASSISTANT_TOKEN_SECRET", "isolated-assistant-station-test-token")
    monkeypatch.delenv("REDIS_URL", raising=False)

    run = assistant_repository.register(command, command.model_dump(), assistant.RunAccess(None))
    saved = db.execute.call_args.args[1]
    assert saved["message"] == command.message

    db.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "request_id": command.request_id,
        "conversation_id": run["conversation_id"],
        "message": saved["message"],
        "execution_context": json.loads(saved["context"]),
    }
    db.execute.return_value.mappings.return_value.all.return_value = [
        {"message": saved["message"], "answer": "종로 3가역에서 내리세요"},
    ]
    monkeypatch.setattr(assistant_queue, "transaction", lambda: nullcontext(db))
    job = assistant_queue.PostgresAssistantQueue().load(Claim(run["run_id"], 1, 30))

    assert job.query.message == command.message
    assert job.history == ((command.message, "종로 3가역에서 내리세요"),)


def test_a06_masks_stored_question_and_returned_answer(client, monkeypatch):
    monkeypatch.setenv("ASSISTANT_PROVIDER", "openai")

    class Runner:
        def run(self, job, step):
            return AgentResult(answer="답변 예시 9001018000000")

    monkeypatch.setattr(assistant_runner, "get_runner", Runner)
    submitted = submit(client, message="축제 문의 900101-1000000")
    assert submitted.status_code == 202
    run = submitted.json()
    assert mock_store.assistant_runs[run["run_id"]].request.message == "축제 문의 [주민번호]"

    headers = run_headers(run)
    assert client.get(run["status_url"], headers=headers).json()["run_status"] == "running"
    completed = client.get(run["status_url"], headers=headers)
    assert completed.status_code == 200
    assert completed.json()["run_status"] == "succeeded"
    assert completed.json()["answer"] == "답변 예시 [주민번호]"


def test_default_fallback_and_configured_festival_runner(monkeypatch):
    monkeypatch.delenv("ASSISTANT_FESTIVAL_RUNNER", raising=False)
    def missing(module):
        raise ModuleNotFoundError(name=module)

    monkeypatch.setattr(assistant_runner, "import_module", missing)
    job = RunInput("run_000001", AssistantRequest(request_id="runner-test", message="축제"))
    nodes = []
    result = get_runner().run(job, nodes.append)
    assert result.is_mock
    assert result.answer
    assert nodes == ["supervisor", "festival"]

    async def run(received, step):
        assert received is job
        step("festival")
        return {"answer": "실행 결과"}

    monkeypatch.setenv("ASSISTANT_FESTIVAL_RUNNER", "agents.test_festival:run")
    monkeypatch.setattr(assistant_runner, "import_module", lambda _: SimpleNamespace(run=run))
    result = get_runner().run(job, nodes.append)
    assert not result.is_mock
    assert result.answer == "실행 결과"
    assert nodes[-1] == "festival"


def test_openai_provider_uses_real_runner_with_in_memory_run_store(client, monkeypatch):
    monkeypatch.setenv("ASSISTANT_PROVIDER", "openai")

    class Runner:
        def run(self, job, step):
            step("supervisor")
            step("festival")
            return AgentResult(answer=f"실제 runner 답변: {job.query.message}")

    monkeypatch.setattr(assistant_runner, "get_runner", lambda: Runner())
    run = submit(client, message="연결 확인").json()
    assert run["is_mock"] is False

    first = client.get(run["status_url"], headers=run_headers(run)).json()
    assert first["run_status"] == "running"
    second = client.get(run["status_url"], headers=run_headers(run)).json()
    assert second["run_status"] == "succeeded"
    assert second["answer"] == "실제 runner 답변: 연결 확인"
    assert second["is_mock"] is False


def test_openai_provider_records_missing_key_as_a_failed_run(client, monkeypatch):
    monkeypatch.setenv("ASSISTANT_PROVIDER", "openai")
    monkeypatch.setenv("ASSISTANT_FESTIVAL_RUNNER", "agents.festival_agent:run")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    run = submit(client).json()
    headers = run_headers(run)

    assert client.get(run["status_url"], headers=headers).json()["run_status"] == "running"
    failed = client.get(run["status_url"], headers=headers)
    assert failed.status_code == 200
    assert failed.json()["run_status"] == "failed"
    assert failed.json()["error"] == assistant.failure(retryable=False)
    assert failed.json()["is_mock"] is False
    assert client.get(run["status_url"], headers=headers).json() == failed.json()


@dataclass
class UpstreamError(Exception):
    status_code: int


@pytest.mark.parametrize(("error", "retry"), [
    (TimeoutError(), True), (UpstreamError(429), True), (UpstreamError(503), True),
    (UpstreamError(401), False), (RuntimeError(), False),
])
def test_retry_only_transient_agent_failures(error, retry):
    assert is_transient(error) is retry


def _hang(send, claim):
    with send:
        time.sleep(10)


def _return_result(send, claim):
    with send:
        send.send((AgentResult(answer="완료"), False))


def test_attempt_process_is_hard_bounded():
    started = time.monotonic()
    result, retry = assistant_worker.run_attempt(Claim("run_000001", 1, 0.5), target=_hang)
    assert retry and result.error_code == "AI_AGENT_FAILED"
    assert time.monotonic() - started < 5
    # Windows 호스트의 Docker 바인드 마운트에서는 spawn/import가 5초를 넘을 수 있다.
    result, retry = assistant_worker.run_attempt(Claim("run_000001", 2, 15), target=_return_result)
    assert not retry and result.answer == "완료"


def test_postgres_sse_drains_each_notification_packet(monkeypatch):
    class Listener:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def execute(self, statement):
            pass

        async def notifies(self, **_):
            for payload in ("supervisor", "festival", "terminal"):
                yield SimpleNamespace(payload=payload)

    async def connect():
        return Listener()

    queued = {"run_status": "queued"}
    done = {"run_status": "succeeded", "answer": "완료"}
    snapshots = iter((queued, done))

    async def snapshot(*_):
        return next(snapshots)

    monkeypatch.setattr(job_events, "_listen_connection", connect)
    monkeypatch.setattr(job_events, "_snapshot", snapshot)

    async def receive():
        access = assistant.RunAccess(uuid4())
        events = job_events._postgres_events("run_000001", access, queued, assistant.now() + assistant.TOKEN_TTL)
        return [event async for event in events]

    packets = asyncio.run(receive())
    assert len(packets) == 5
    assert '"node": "supervisor"' in packets[1]
    assert '"node": "festival"' in packets[2]
    assert "event: token" in packets[3]
    assert "event: done" in packets[4]
