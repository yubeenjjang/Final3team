"""부록 A 자원 제한(입력 길이·도구 시간·모델 시간)을 모의로 확인한다 (가드레일 설계서 G-IN-1 길이, G-TOOL-3, G-OPS-3).

실제 LLM·API·DB는 부르지 않는다. 시간이 걸리는 호출은 진짜로 기다리지 않고,
① 정한 제한값이 호출에 그대로 넘어가는지 ② 시간 초과가 나면 지어낸 답 없이 실패로 끝나는지를 본다.
"""
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
import pytest
from pydantic import ValidationError

from agents import festival_agent
from agents.healing_model import generate_diagnosis
from agents.rag.relevance import select_relevant_candidate
from agents.tools import FESTIVAL_TOOLS, ToolExecutor
from api.jobs import assistant_worker
from api.jobs.assistant_runner import is_transient
from api.schemas.assistant import AssistantRequest
from api.services import assistant


# ── 입력 길이: 챗봇 질문 1~500자 (HTTP 422는 tests/api/test_step3_assistant.py가 따로 확인) ──

def test_question_of_500_chars_is_accepted_and_501_is_rejected():
    AssistantRequest(request_id="limit-test-0001", message="가" * 500)
    with pytest.raises(ValidationError) as caught:
        AssistantRequest(request_id="limit-test-0002", message="가" * 501)
    assert caught.value.errors()[0]["loc"] == ("message",)


def test_empty_question_is_rejected():
    with pytest.raises(ValidationError):
        AssistantRequest(request_id="limit-test-0003", message="")


# ── 도구 호출 시간: 호출마다 5초, 넘으면 TOOL_TIMEOUT으로 끝내고 다시 부르지 않음 ──

def test_tool_call_uses_five_second_limit_by_default():
    seen = []

    def transport(request, timeout_s):
        seen.append(timeout_s)
        return 200, {}, {"items": [], "total": 0}

    ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=transport).execute(
        "search_festivals", {"q": "빛축제"})
    assert seen == [5.0]


def test_tool_timeout_fails_closed_without_retry():
    calls = []

    def slow(request, timeout_s):
        calls.append(timeout_s)
        raise TimeoutError("timed out")

    result = ToolExecutor("http://example.test/api/v1", FESTIVAL_TOOLS, transport=slow).execute(
        "search_festivals", {"q": "빛축제"})
    assert result["ok"] is False
    assert result["error"]["code"] == "TOOL_TIMEOUT"
    assert "data" not in result
    assert len(calls) == 1


# ── 모델 호출 시간 ──

class _TimeoutClient:
    """챗봇 모델 호출 자리. 만든 시점의 timeout 값을 기록하고, 호출하면 시간 초과를 낸다."""

    def __init__(self, record, **kwargs):
        record.append(kwargs.get("timeout"))
        self.posts = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def post(self, url, **kwargs):
        self.posts += 1
        raise httpx2.ReadTimeout("model timed out", request=httpx2.Request("POST", url))


def test_chatbot_model_call_uses_25_second_limit_and_timeout_is_not_answered(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-not-a-key")
    record = []
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **kw: _TimeoutClient(record, **kw))
    job = SimpleNamespace(query=AssistantRequest(
        request_id="limit-test-0004", message="이번 주말 축제 알려줘", reference_date="2026-12-18"))

    with pytest.raises(httpx2.TimeoutException) as caught:
        festival_agent.run(job, lambda _node: None)

    assert record == [25.0]
    # 워커는 시간 초과를 "잠깐 실패"로 보고 고정 실패 코드로 저장한다(지어낸 답 없음).
    assert is_transient(caught.value) is True


def test_worker_turns_model_timeout_into_fixed_failure_code():
    result, retry = assistant_worker._attempt_failure(is_transient(TimeoutError("slow")))
    assert retry is True
    assert result.error_code == assistant.FAILURE_CODE
    assert result.answer is None


def test_rag_candidate_selection_uses_7_second_limit_and_caller_can_catch_timeout():
    seen = []

    def slow(req, timeout):
        seen.append(timeout)
        raise TimeoutError("timed out")

    with pytest.raises(OSError):   # 호출하는 쪽(agents/rag/edition_info.py)이 OSError를 잡아 "근거 없음"으로 처리한다
        select_relevant_candidate("운영 시간 알려줘", {"official_notice": [{"content": "운영 시간 안내\n운영 10~22시"}]},
                                  api_key="test-only-not-a-key", model="gpt-4o-mini", urlopen=slow)
    assert seen == [7]


def test_healing_judgment_stops_within_total_deadline():
    """진단·복구 판단: 호출마다 최대 8초, 재시도 포함 전체 17초. 기한이 지나면 더 부르지 않는다."""
    calls = []
    clock = iter([0.0, 0.0, 16.5, 16.5])   # 첫 호출 뒤 16.5초가 흐른 상황

    def slow(req, timeout):
        calls.append(timeout)
        raise TimeoutError("timed out")

    context = {"incident_id": "inc-1", "metric_id": "metric-1", "facts": {}}
    with patch("agents.healing_model.time.monotonic", lambda: next(clock)), \
            patch("agents.healing_model.time.sleep"):
        with pytest.raises(TimeoutError):
            generate_diagnosis(context, api_key="test-only-not-a-key", urlopen=slow)
    assert calls == [8]   # 남은 시간이 1초 이하라 재시도하지 않음
