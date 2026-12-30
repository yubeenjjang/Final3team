"""A06 authorization, response formats and privacy rules shared by both providers."""

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic
from typing import Protocol
from uuid import UUID

from api.errors import ApiError

TOKEN_TTL = timedelta(minutes=10)
KST = timezone(timedelta(hours=9))
TERMINAL = {"succeeded", "failed"}
FAILURE_CODE = "AI_AGENT_FAILED"
FAILURE_MESSAGE = "답변을 만들지 못했어요. 축제 검색과 귀가 조회는 그대로 쓸 수 있어요."
ROUTE_ANSWER = "경로를 찾았어요. 귀가 화면에서 확인하세요."
ROUTE_PENDING_ANSWER = "경로를 찾는 중이에요. 귀가 화면에서 확인하세요."
ROUTE_CHECK_ANSWER = "귀가 화면에서 경로를 확인해 주세요."
ROUTE_FORBIDDEN_ANSWER = "이 경로는 볼 수 없어요."
ROUTE_EXPIRED_ANSWER = "경로 조회 시간이 지났어요. 새로 요청해 주세요."
ROUTE_TOOLS = frozenset({"request_return_route", "get_route_request_status"})
NODES = frozenset({"supervisor", "festival", "festival_agent", "route", "route_agent"})
ANONYMOUS_COOKIE = "noldaga_assistant"
_SESSION_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")

_RRN = re.compile(
    r"(?<!\d)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])"
    r"[- ]?[1-8][0-9*]{6}(?!\d)"
)
_CONTACT = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}"
    r"|(?<!\d)(?:\+82[ .-]?)?(?:0?1[016789]|0[2-6]\d?|070|050\d?)[ .-]?\d{3,4}[ .-]?\d{4}(?!\d)"
)
_ADDRESS = re.compile(
    r"(?<![가-힣0-9·])"
    # Keep ordinary phrases such as "도착하면 이동 10분" out of the district match.
    r"(?P<district>(?:(?!(?:혹시|다시|즉시|반드시|그래도)\s|[가-힣]*(?:려면|하면|우면|으면|다면)\s)"
    r"[가-힣]+(?:도|시|군|구|읍|면)\s+){0,5})"
    r"(?P<name>[가-힣0-9·]+(?:로|길|동|리|(?<=[0-9])가))\s*"
    r"(?P<subdivision>(?:[0-9]+(?:번)?길|[0-9]+가)\s*)?"
    r"(?P<number>\d+(?:-\d+)?)"
    r"(?:\s*(?:번지|[0-9-]+(?:동|층|호(?!선))))*"
)
_NUMBERED_STATION = re.compile(r"가[ \t]*역")
_NON_ADDRESS_UNIT = re.compile(
    r"(?:분|시간?|초|일|박|월|년|주(?:년)?|명|인|회|등|위|개|가지|곳|(?:만|천)?원|k?m|미터|%|코스|번[ \t]*출구|번째|정거장|종|석|팀)"
    r"(?:간|쯤|씩|부터|까지|에(?:서|는)?|으로|로|보다|은|는|이|가|을|를|도|만|입니다|이에요|이면)?"
    r"(?![가-힣A-Za-z0-9])"
)
_ORDINARY_RO_WORDS = {
    "바로", "곧바로", "새로", "서로", "따로", "별도로", "그대로", "이대로", "차례로", "차례대로", "순서대로",
    "최대로", "추가로", "무료로", "유료로", "위로", "아래로", "뒤로", "가로", "세로", "실제로", "스스로",
    "주로", "대체로", "단체로", "코스로", "실내로", "야외로", "무대로", "즉시로", "경로",
}
_ORDINARY_RO_ENDINGS = (
    "으로", "버스로", "지하철로", "전철로", "기차로", "열차로", "택시로", "자동차로", "자전거로",
    "도보로", "전화로", "문자로", "번호로", "통화로", "신문고로", "안내로", "데스크로", "소방서로", "경찰서로",
)
_ORDINARY_PLACE_WORDS = {
    "활동", "운동", "행동", "공동", "자동", "자리", "우리", "마리", "요리", "정리", "관리",
    "처리", "소리", "빨리", "미리", "멀리", "공공누리",
}


def uses_assistant_db() -> bool:
    return os.environ.get("ASSISTANT_PROVIDER") == "db"


def uses_assistant_openai() -> bool:
    """Use the in-memory run store with the configured real agent runner.

    This mode is intended for local UI verification where PostgreSQL and the
    separate worker are not running. Production keeps the DB-backed worker.
    """
    return os.environ.get("ASSISTANT_PROVIDER") == "openai"


def now() -> datetime:
    return datetime.now(timezone.utc)


def _mask_address(match: re.Match[str]) -> str:
    name, number = match.group("name", "number")
    if match["subdivision"]:
        return "[주소]"
    plain_number = number.isdecimal() and match.end("number") == match.end()
    if plain_number and name.endswith("로") and _NUMBERED_STATION.match(match.string, match.end()):
        return match[0]
    if plain_number and number == "119" and match.string.startswith("안전센터", match.end()):
        return match[0]
    if name in _ORDINARY_RO_WORDS or name.endswith(_ORDINARY_RO_ENDINGS):
        return match[0]
    if match["district"] or name == "젊음의거리":
        return "[주소]"
    if name in _ORDINARY_PLACE_WORDS or name.endswith("거리"):
        return match[0]
    if plain_number and _NON_ADDRESS_UNIT.match(match.string, match.end()):
        return match[0]
    return "[주소]"


def mask_private_text(value: str) -> str:
    value = _RRN.sub("[주민번호]", value)
    return _ADDRESS.sub(_mask_address, _CONTACT.sub("[연락처]", value))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def matches(expected: str | None, candidate: str | None) -> bool:
    return bool(expected and candidate and hmac.compare_digest(expected, candidate))


def anonymous_session(value: str | None) -> str | None:
    return value if value and _SESSION_FORMAT.fullmatch(value) else None


@dataclass(frozen=True)
class RunAccess:
    user_id: UUID | None
    run_token: str | None = field(default=None, repr=False)
    session: str | None = field(default=None, repr=False)
    route_token: str | None = field(default=None, repr=False)

    @property
    def token_hash(self) -> str | None:
        return digest(self.run_token) if self.run_token else None

    @property
    def session_hash(self) -> str | None:
        return digest(self.session) if self.session else None


def require_access(access: RunAccess) -> None:
    if access.user_id is None and not access.run_token:
        raise ApiError(401, "UNAUTHORIZED", "챗봇 작업 조회 토큰을 보내 주세요.")


def authorize_run(owner: UUID | None, token_hash: str | None, queued_at: datetime, access: RunAccess) -> None:
    if access.user_id is not None:
        if access.user_id == owner:
            return
        raise forbidden()
    if owner is not None or not matches(token_hash, access.token_hash):
        raise forbidden()
    if now() >= queued_at + TOKEN_TTL:
        raise ApiError(401, "UNAUTHORIZED", "챗봇 작업 조회 토큰이 만료됐어요.")


def authorize_replay(
    owner: UUID | None, session_hash: str | None, token_hash: str | None, queued_at: datetime, access: RunAccess,
) -> None:
    if owner is None and access.user_id is None and matches(session_hash, access.session_hash):
        return
    authorize_run(owner, token_hash, queued_at, access)


def owns_route_origin(
    conversation_id: str | None, origin_conversation_id: str | None, owner: UUID | None,
    session_hash: str | None, access: RunAccess,
) -> bool:
    # A06 has already authorized access to the supplied conversation.
    if conversation_id is None or conversation_id != origin_conversation_id or owner != access.user_id:
        return False
    return owner is not None or matches(session_hash, access.session_hash)


def authorize_route_context(
    owned: bool, token_hash: str | None, submitted_at: datetime, access: RunAccess,
) -> None:
    if not owned and not (access.route_token and matches(token_hash, digest(access.route_token))):
        raise forbidden()
    if now() >= submitted_at + TOKEN_TTL:
        raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰이 만료됐어요.")


def forbidden() -> ApiError:
    return ApiError(403, "FORBIDDEN", "이 챗봇 작업 또는 대화에 접근할 수 없어요.")


def not_found() -> ApiError:
    return ApiError(404, "RUN_NOT_FOUND", "챗봇 작업을 찾을 수 없어요.")


def conflict() -> ApiError:
    return ApiError(409, "IDEMPOTENCY_CONFLICT", "이미 다른 본문에 사용한 요청 ID입니다.")


def unavailable() -> ApiError:
    return ApiError(503, FAILURE_CODE, "챗봇 작업 저장소에 연결할 수 없어요.", True)


def failure(code: str = FAILURE_CODE, retryable: bool = True) -> dict[str, object]:
    return {"code": code, "message": FAILURE_MESSAGE, "retryable": retryable}


def accepted(run_id: str, conversation_id: str, status: str, token: str, is_mock: bool) -> dict[str, object]:
    status_url = f"/api/v1/assistant/runs/{run_id}"
    return {
        "run_id": run_id, "conversation_id": conversation_id, "run_status": status,
        "status_url": status_url, "events_url": f"{status_url}/events",
        "run_access_token": token, "retry_after_s": 1, "is_mock": is_mock,
    }


def canonical_body(body: object) -> str:
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def notify_channel(run_id: str) -> str:
    return "assistant_" + run_id


def run_payload(
    row: Mapping, *, route_id: str | None, route: dict | None, route_token: str | None,
    route_festival_id: str | None,
) -> dict[str, object]:
    status = row["run_status"]
    route_output = row["route_request_id"] or (route_id if route_id != row["context_route_id"] else None)
    answer = route_answer(row["answer"], route, route_output, row["used_tools"]) if status == "succeeded" else None
    return {
        "run_id": row["run_id"], "conversation_id": row["conversation_id"],
        "run_status": status, "run_kind": row["run_kind"],
        "answer": answer,
        "result": row["result"] if status == "succeeded" else None,
        "used_tools": row["used_tools"], "evidence": row["evidence"] if status == "succeeded" else [],
        "route_request_id": route_id, "route_access_token": route_token, "route": route,
        "route_festival_id": route_festival_id,
        "error": failure(row["error_code"], row["error_retryable"]) if status == "failed" else None,
        "queued_at": row["queued_at"].astimezone(KST).isoformat(),
        "started_at": row["started_at"].astimezone(KST).isoformat() if row["started_at"] else None,
        "ended_at": row["ended_at"].astimezone(KST).isoformat() if row["ended_at"] else None,
        "is_mock": row["is_mock"],
    }


def route_answer(
    answer: str | None, route: dict | None, route_output_id: str | None, used_tools: list[dict],
) -> str | None:
    if not answer:
        return answer
    status = route["status"] if route else None
    route_output = route_output_id or any(tool["tool"] in ROUTE_TOOLS for tool in used_tools)
    if status == "clarification_needed" or not route_output:
        return mask_private_text(answer)
    if status == "forbidden":
        return ROUTE_FORBIDDEN_ANSWER
    if status == "failed" and route["code"] in ("ROUTE_ACCESS_EXPIRED", "ROUTE_RESULT_EXPIRED"):
        return ROUTE_EXPIRED_ANSWER
    if status == "failed" and route["code"] == "ROUTE_SECONDARY_SYNC_ONLY":
        return "이 경로는 다시 조회할 수 없어요. 새 귀가 경로를 요청하거나 기존 귀가 화면을 확인해 주세요."
    if status == "ready":
        notice = route.get("crowd_notice")
        return f"{ROUTE_ANSWER} {notice}" if isinstance(notice, str) and notice else ROUTE_ANSWER
    return ROUTE_PENDING_ANSWER if status == "pending" else ROUTE_CHECK_ANSWER


class AssistantRateLimit(Protocol):
    def retry_after(self, keys: tuple[str, ...], limit: int) -> int | None: ...


class MemoryAssistantRateLimit:
    def __init__(self) -> None:
        self._lock = Lock()
        self._window = -1
        self._counts: dict[str, int] = {}

    def retry_after(self, keys: tuple[str, ...], limit: int) -> int | None:
        seconds = int(monotonic())
        window, elapsed = divmod(seconds, 60)
        with self._lock:
            if window != self._window:
                self._counts.clear()
                self._window = window
            if any(self._counts.get(key, 0) >= limit for key in keys):
                return 60 - elapsed
            for key in keys:
                self._counts[key] = self._counts.get(key, 0) + 1
        return None


rate_limit: AssistantRateLimit = MemoryAssistantRateLimit()


def enforce_rate_limit(ip: str, user_id: UUID | None) -> None:
    from api.auth.tokens import positive_setting

    ip_key = "ip:" + digest(ip)
    keys = (ip_key,) if user_id is None else (ip_key, f"user:{user_id}")
    retry = rate_limit.retry_after(keys, positive_setting("ASSISTANT_RATE_LIMIT_PER_MIN", 10))
    if retry is not None:
        raise ApiError(429, "RATE_LIMITED", "질문이 많아 잠시 후 다시 시도해 주세요.", True, retry_after=retry)
