"""OpenAI-backed assistant runner used by the A06 worker.

The worker passes only the already-authorized and privacy-masked RunInput. This
module intentionally does not receive database credentials or user tokens.
"""

from __future__ import annotations

import os
from typing import Any

import httpx2


DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"

SYSTEM_PROMPT = """당신은 한국 축제 서비스 '놀다가'의 AI 안내 챗봇입니다.
항상 한국어로 짧고 명확하게 답하세요.
확인되지 않은 축제 일정, 장소, 혼잡도, 날씨, 교통 통제와 경로를 만들어 내지 마세요.
현재 요청에 검증된 서비스 데이터가 포함되지 않았다면 최신 정보라고 단정하지 말고,
축제 탭·지도 탭·동행 탭·귀가 탭에서 확인하도록 안내하세요.
사용자의 개인정보를 요구하거나 답변에 추측해서 포함하지 마세요.
동행 신청, 메시지 전송, 예약처럼 상태를 바꾸는 행동을 실행했다고 말하지 마세요.
"""


def _required_setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name}가 설정되지 않았습니다.")
    return value


def _content(response: httpx2.Response) -> str:
    response.raise_for_status()
    try:
        value: Any = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise RuntimeError("OpenAI 응답 형식을 확인할 수 없습니다.") from error
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError("OpenAI가 빈 답변을 반환했습니다.")
    return value.strip()


def run(job, step):
    """Return an AgentResult-compatible mapping for ``FestivalAgentRunner``."""

    step("supervisor")
    api_key = _required_setting("OPENAI_API_KEY")
    model = os.environ.get("OPENAI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    base_url = os.environ.get("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL).strip().rstrip("/")
    context = job.query.context
    context_lines = [f"기준 날짜: {job.query.reference_date}"] if job.query.reference_date else []
    if context.festival_id:
        context_lines.append(f"선택된 축제 ID: {context.festival_id}")
    if context.route_request_id:
        context_lines.append(f"선택된 귀가 요청 ID: {context.route_request_id}")
    user_content = "\n".join([*context_lines, f"사용자 질문: {job.query.message}"])

    step("festival")
    with httpx2.Client(timeout=25.0) as client:
        response = client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.2,
                "max_tokens": 800,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
            },
        )
    return {"answer": _content(response), "is_mock": False}

