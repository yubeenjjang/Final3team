"""맞춤 추천 5유형 LLM 클라이언트(주입식 + FakeLLM)."""

import json
import os
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import httpx2

DEFAULT_MODEL = "gpt-6.2-sol"
MODEL_ENV_VAR = "FIVE_TYPES_MODEL"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
# 12/16 오현 결정 — 3회 반복 시험(Codex high)과 같은 조건. temperature는 계속 보내지 않음.
REASONING_EFFORT = "high"

RESPONSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answers"],
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["qid", "verdict", "evidence", "conditions", "reason"],
                "properties": {
                    "qid": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["yes", "no", "unknown"]},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["source_id", "field", "quote"],
                            "properties": {
                                "source_id": {"type": "string"},
                                "field": {"type": "string"},
                                "quote": {"type": "string"},
                            },
                        },
                    },
                    "conditions": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


class LLMError(RuntimeError):
    """LLM 호출 또는 응답 파싱 실패."""

    def __init__(
        self, message: str, *, http_status: int | None = None, usage: dict[str, Any] | None = None,
        raw_response: Any = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.usage = usage
        self.raw_response = raw_response


def _without_credentials(value: Any, api_key: str) -> Any:
    """응답이 요청의 인증 정보를 되돌려 주면 기록과 검증 전에 가린다."""
    if isinstance(value, str):
        return value.replace(f"Bearer {api_key}", "[가림]").replace(api_key, "[가림]")
    if isinstance(value, dict):
        return {
            _without_credentials(key, api_key): _without_credentials(item, api_key)
            for key, item in value.items()
            if key.casefold() != "authorization"
        }
    if isinstance(value, list):
        return [_without_credentials(item, api_key) for item in value]
    return value


def resolve_model(model: str | None = None) -> str:
    if model and model.strip():
        return model.strip()
    env_model = os.environ.get(MODEL_ENV_VAR, "").strip()
    return env_model or DEFAULT_MODEL


class FiveTypesLLMClient(Protocol):
    model: str

    def judge(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        ...


class OpenAIChatLLMClient:
    """OpenAI Chat Completions API(structured output) 얇은 httpx2 클라이언트.

    gpt-6.2-sol은 temperature 기본값(1)만 받으므로 temperature를 보내지 않는다(2026-12-01 사전 시험 400 확인).
    판정 흔들림은 3회 반복 일관성으로 측정한다.
    """

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 120.0,  # 긴 원문은 응답이 60초 가까이 걸림(12/1 DDP 건축투어 59초·시간 초과 2회)
        http_client: httpx2.Client | None = None,
        response_schema: dict[str, Any] = RESPONSE_JSON_SCHEMA,
    ) -> None:
        self.model = resolve_model(model)
        self._api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "").strip()
        self._base_url = (
            base_url or os.environ.get("OPENAI_BASE_URL") or DEFAULT_OPENAI_BASE_URL
        ).rstrip("/")
        self._timeout = timeout
        self._http_client = http_client
        self._response_schema = response_schema

    def build_payload(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        messages = [{"role": "user", "content": user_prompt}]
        if system_prompt:
            messages.insert(0, {"role": "system", "content": system_prompt})
        return {
            "model": self.model,
            "reasoning_effort": REASONING_EFFORT,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "five_types_judgment",
                    "strict": True,
                    "schema": self._response_schema,
                },
            },
        }

    def judge(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self._api_key:
            raise LLMError("OPENAI_API_KEY가 설정되지 않았습니다.")
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = self.build_payload(system_prompt=system_prompt, user_prompt=user_prompt)

        own_client = self._http_client is None
        client = self._http_client or httpx2.Client(timeout=self._timeout)
        try:
            response = client.post(url, headers=headers, json=payload)
        except httpx2.HTTPError as exc:
            raise LLMError(f"OpenAI 요청 실패: {exc.__class__.__name__}") from None
        finally:
            if own_client:
                client.close()

        try:
            body = response.json()
        except ValueError:
            body = None
        usage = body.get("usage") if isinstance(body, dict) else None
        usage = _without_credentials(usage, self._api_key) if isinstance(usage, dict) else None
        if response.status_code != 200:
            raise LLMError(
                f"OpenAI 응답 오류: HTTP {response.status_code}", http_status=response.status_code, usage=usage,
            )

        try:
            content = body["choices"][0]["message"]["content"]
            if isinstance(content, str):
                content = content.strip()
                if content.startswith("```"):
                    content = content.split("\n", 1)[1].removesuffix("```").strip()
                parsed = json.loads(content)
            elif isinstance(content, dict):
                parsed = content
            else:
                raise ValueError("지원하지 않는 응답 본문 형식")
        except (KeyError, IndexError, TypeError, ValueError):
            raise LLMError("OpenAI JSON 응답 파싱 실패", usage=usage) from None

        parsed = _without_credentials(parsed, self._api_key)
        if not isinstance(parsed, dict):
            raise LLMError("OpenAI 응답이 JSON 객체가 아닙니다.", usage=usage, raw_response=parsed)
        if self._response_schema is RESPONSE_JSON_SCHEMA and not isinstance(parsed.get("answers"), list):
            raise LLMError("OpenAI 응답에 answers 배열이 없습니다.", usage=usage, raw_response=parsed)
        if usage is not None:
            parsed["usage"] = usage
        return parsed


class FakeLLM:
    """시험용 가짜 LLM. 외부 네트워크를 절대 호출하지 않는다."""

    def __init__(
        self,
        responder: dict[str, Any] | Mapping[str, dict[str, Any]] | Callable[[str, str], dict[str, Any]],
        *,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self.model = model
        self._responder = responder
        self.calls: list[tuple[str, str]] = []

    def judge(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        self.calls.append((system_prompt, user_prompt))
        response = self._respond(system_prompt, user_prompt)
        return {"usage": {"prompt_tokens": 12, "completion_tokens": 8, "reasoning_tokens": 3}, **response}

    def _respond(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if callable(self._responder):
            return self._responder(system_prompt, user_prompt)
        if isinstance(self._responder, Mapping):
            if "answers" in self._responder or "판단" in self._responder:
                return dict(self._responder)
            for key, value in self._responder.items():
                if key in user_prompt:
                    return dict(value)
        raise LLMError("FakeLLM에 일치하는 가짜 응답이 없습니다.")
