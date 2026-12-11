"""Connect approved knowledge retrieval to the existing A06 worker."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, timezone
from urllib.parse import urlsplit

from httpx2 import HTTPError
from psycopg import Error as PostgresError
from sqlalchemy.exc import SQLAlchemyError

from agents.rag.embedding import MODEL, embed_texts
from agents.rag.safety_question import answer_from_safety_retrieval
from agents.rag.search import search_chat_evidence
from agents.safety_gate import emergency_notice
from api.jobs.assistant_runner import AgentResult, AgentRunner, Evidence, RunInput, UsedTool
from shared.db import session as sessions

_NO_EVIDENCE = "현재 확인된 공식 자료에서는 해당 정보를 확인하기 어렵습니다."
_UNAVAILABLE = "안내 문서를 지금 확인할 수 없어요. 잠시 후 다시 시도해 주세요."
_INTENTS = {
    "companion_safety": r"동행.{0,32}(?:돈|송금|참가비|차를|차에|따라|몰래|촬영|협박|강요|연락|외진|신체접촉|믿고|개인정보|전화번호|집 주소|재촉|안전)|"
                        r"(?:상대(?:방)?|처음 만난).{0,32}(?:따라|몰래|촬영|송금|강요|외진|협박)|인증된 회원.{0,18}믿고",
    "festival_safety": r"(?:축제장|야외 축제|인파|군중|천둥|번개).{0,32}(?:몰리|잃어버|피하|대피|쓰러|천둥|번개|안전|어떻게 해야)|안전수칙",
    "accessibility": r"(?:휠체어|교통약자|할머니|할아버지|임산부|수유실|유모차|부모님|유아|아기).{0,45}(?:어떻게|뭘|확인|주의|이용|이동|편의|갈 수|가려)",
    "festival_guide": r"(?:광화문 마켓|서울빛초롱축제|축제|이 행사).{0,50}(?:입장료|반입|외부 음식|강아지|반려동물|우천|취소|유의사항|주의사항|이용수칙)|"
                      r"(?:비가|비 오면).{0,18}축제.{0,18}취소",
    "app_guide": r"(?:놀다가|이 앱|앱에서).{0,32}(?:어떻게|할 수|신고|차단|저장|보관|사용)|"
                 r"관심 축제.{0,16}(?:저장|모아)|동행.{0,14}(?:모집|신고|차단).{0,16}(?:어떻게|방법)|동행.{0,14}어떻게.{0,8}(?:신고|차단)|혼잡 적은 길.{0,25}(?:이동 편한 길|차이)",
}
_LIVE = re.compile(r"혼잡도|현재 날씨|지금 날씨|귀갓길|귀가 경로|가는 길|축제 추천")
# Display user-facing, reviewed advice, leaving curation notes and internal references in the DB.
_PUBLIC_NOTE = re.compile(
    r"^-\s*\*\*(?:안내|행동|행동요령|대응|주의|주의사항|안전 안내|후속 조치|답변|확인 필요|긴급|"
    r"핵심 안내|현재 확인된 내용|공식 확인|바로 할 일|유의사항|즉시 행동|예방|안내 한계|확인 방법|단계|이용 방법)\s*[:：]?\*\*\s*[:：]?\s*(.+)$", re.M
)


def classify_knowledge(question: str) -> tuple[str, ...]:
    return tuple(category for category, pattern in _INTENTS.items() if re.search(pattern, question))


def _approved_url(value: str) -> str:
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("unusable RAG source URL")
    return value


def _checked_date(sources: list) -> str | None:
    dates = []
    for source in sources:
        value = source.get("checked_at") if isinstance(source, dict) else None
        if isinstance(value, str):
            try:
                dates.append(date.fromisoformat(value[:10]))
            except ValueError:
                continue
    return min(dates).isoformat() if dates else None


def _answer_section(question: str, row: dict, category: str) -> str | None:
    content = "\n".join(_PUBLIC_NOTE.findall(row["content"]))
    if not content:
        return None
    if category not in ("festival_safety", "companion_safety"):
        return content
    # Reuse Dayoung's source and citation validation with a deterministic excerpt.
    row = dict(row, document_id=str(row["document_id"]), chunk_id=str(row["chunk_id"]))
    result = answer_from_safety_retrieval(
        {"status": "candidates", "candidates": [row]}, question=question,
        generate=lambda _, __: {"decision": "answer", "answer": content,
                                "citation_ids": [row["document_id"]]},
    )
    return result["answer"]


def approved_knowledge(question: str, categories: tuple[str, ...], festival_id: str | None) -> AgentResult:
    as_of = datetime.now(timezone.utc)
    try:
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        version = os.environ.get("ASSISTANT_RAG_EMBEDDING_VERSION", "").strip()
        app_version = os.environ.get("APP_GUIDE_VERSION", "").strip()
        eligible = [c for c in categories if (c != "festival_guide" or festival_id)
                    and (c != "app_guide" or app_version)]
        if not eligible:
            return AgentResult(answer=_NO_EVIDENCE)
        if not key or not version:
            return _unavailable("RAG_NOT_CONFIGURED")
        distance = float(os.environ.get("ASSISTANT_RAG_MAX_DISTANCE", "0.35"))
    except ValueError:
        return _unavailable("RAG_NOT_CONFIGURED")
    try:
        vectors, _ = embed_texts([question], key, timeout=5)
    except (OSError, ValueError):
        return _unavailable("RAG_EMBEDDING_UNAVAILABLE")

    answers, evidence = [], []
    try:
        with closing(sessions._service_engine().raw_connection()) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '2000ms'")
            for category in eligible:
                row = search_chat_evidence(
                    connection, category=category, query_vector=vectors[0], as_of=as_of,
                    embedding_model=MODEL, embedding_version=version, festival_id=festival_id,
                    app_version=app_version, max_distance=distance,
                )
                if row is None:
                    continue
                try:
                    text = _answer_section(question, row, category)
                    url = _approved_url(row["source_url"])
                except ValueError:
                    continue
                if text:
                    evidence.append(Evidence(
                        type="rag_document", provider="rag", ref=str(row["document_id"]),
                        queried_at=as_of, title=row["title"], publisher=row["publisher"],
                        authored_by=row["authored_by"], source_url=url,
                        source_checked_on=_checked_date(row["basis_sources"] or []),
                    ))
                    answers.append(text)
    except (PostgresError, SQLAlchemyError):
        return _unavailable("RAG_SEARCH_UNAVAILABLE")
    except ValueError:
        return _unavailable("RAG_NOT_CONFIGURED")
    return AgentResult(answer="\n\n".join(answers) or _NO_EVIDENCE,
                       evidence=evidence, used_tools=[UsedTool(tool="search_knowledge", ok=True)])


def _unavailable(code: str) -> AgentResult:
    return AgentResult(answer=_UNAVAILABLE,
                       used_tools=[UsedTool(tool="search_knowledge", ok=False, error_code=code)])


def run_with_knowledge(job: RunInput, step: Callable[[str], None], festival: AgentRunner) -> AgentResult:
    question = job.query.message
    notice = emergency_notice(question)
    if notice:
        return AgentResult(answer=notice)
    if os.environ.get("ASSISTANT_RAG_ENABLED", "").lower() != "true":
        return festival.run(job, step)
    categories = classify_knowledge(question)
    if not categories:
        return festival.run(job, step)
    festival_id = job.query.context.festival_id
    needs_live = bool(_LIVE.search(question))
    needs_selection = "festival_guide" in categories and not festival_id
    try:
        live = festival.run(job, step) if needs_live or needs_selection else None
    except (HTTPError, OSError):
        live = None
    # The route queue replaces answer text to protect provider payloads and
    # addresses. Avoid delivering references to text that will be removed.
    if live and (live.route_request_id or any(
        tool.tool in ("request_return_route", "get_route_request_status") for tool in live.used_tools
    )):
        return live
    if festival_id is None and live and not live.is_mock and any(
        tool.tool == "search_festivals" and tool.ok for tool in live.used_tools
    ):
        festival_id = live.selected_festival_id
    result = approved_knowledge(question, categories, festival_id)
    if not needs_live or live is None or live.answer is None or live.error_code:
        if festival_id and needs_selection and live:
            return result.model_copy(update={
                "selected_festival_id": festival_id, "used_tools": (live.used_tools + result.used_tools)[:50],
            })
        return result
    return live.model_copy(update={
        "answer": f"{live.answer}\n\n{result.answer}"[:12000],
        "evidence": (result.evidence + live.evidence)[:50],
        "used_tools": (live.used_tools + result.used_tools)[:50],
    })
