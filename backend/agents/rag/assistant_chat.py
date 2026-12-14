"""Connect approved knowledge retrieval to the existing A06 worker."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from httpx2 import HTTPError
from psycopg import Error as PostgresError
from sqlalchemy.exc import SQLAlchemyError

from agents.rag.embedding import MODEL, embed_texts
from agents.rag.safety_question import answer_from_safety_retrieval
from agents.rag.relevance import select_relevant_candidate
from agents.rag.search import resolve_chat_edition, search_chat_candidates
from agents.safety_gate import emergency_notice
from api.jobs.assistant_runner import (
    AgentResult, AgentRunner, Evidence, EvidenceReference, FestivalEditionEvidence, RunInput, UsedTool,
)
from shared.db import session as sessions

_NO_EVIDENCE = "현재 확인된 공식 자료에서는 해당 정보를 확인하기 어렵습니다."
_EDITION_NEEDED = "어느 축제 회차인지 확인하기 어려워요. 축제 이름과 개최 연도를 알려 주세요."
_UNAVAILABLE = "안내 문서를 지금 확인할 수 없어요. 잠시 후 다시 시도해 주세요."
_INTENTS = {
    "companion_safety": r"동행.{0,32}(?:돈|송금|입금|티켓값|참가비|차를|차에|따라|몰래|촬영|협박|강요|연락|외진|신체접촉|믿고|개인정보|전화번호|집 주소|재촉|안전)|"
                        r"(?:상대(?:방)?|처음 만난).{0,32}(?:따라|몰래|촬영|송금|강요|외진|협박)|인증된 회원.{0,18}믿고|동행.{0,24}입금|"
                        r"(?:같이|함께)\s*가자는\s*사람.{0,35}(?:돈|송금|입금|보내)",
    "festival_safety": r"(?:축제장|야외 축제|인파|군중|천둥|번개).{0,32}(?:몰리|잃어버|피하|대피|쓰러|천둥|번개|안전|어떻게 해야)|안전수칙",
    "accessibility": r"(?:휠체어|교통약자|할머니|할아버지|임산부|수유실|유모차|부모님|유아|아기).{0,45}(?:어떻게|뭘|확인|주의|이용|이동|편의|갈 수|가려)|수유실|기저귀|젖\s*먹",
    "festival_guide": r"(?:광화문 마켓|서울빛초롱축제|축제|이 행사).{0,50}(?:입장료|반입|외부 음식|강아지|반려동물|우천|취소|유의사항|주의사항|이용수칙)|"
                      r"(?:비가|비 오면).{0,18}축제.{0,18}취소",
    "app_guide": r"(?:놀다가|이 앱|앱에서).{0,32}(?:어떻게|할 수|신고|차단|저장|보관|사용)|"
                 r"관심 축제.{0,16}(?:저장|모아)|동행.{0,14}(?:모집|신고|차단).{0,16}(?:어떻게|방법)|동행.{0,14}어떻게.{0,8}(?:신고|차단)|혼잡 적은 길.{0,25}(?:이동 편한 길|차이)|축제.{0,30}찜.{0,25}(?:다시|보고|어디|저장)",
}
_LIVE = re.compile(r"혼잡도|현재 날씨|지금 날씨|귀갓길|귀가 경로|가는 길|축제 추천")
# Display user-facing, reviewed advice, leaving curation notes and internal references in the DB.
_PUBLIC_NOTE = re.compile(
    r"^-\s*\*\*(?:안내|행동|행동요령|대응|주의|주의사항|안전 안내|후속 조치|답변|확인 필요|긴급|"
    r"핵심 안내|현재 확인된 내용|공식 확인|바로 할 일|유의사항|즉시 행동|예방|안내 한계|확인 방법|단계|이용 방법)\s*[:：]?\*\*\s*[:：]?\s*(.+)$", re.M
)


def classify_knowledge(question: str) -> tuple[str, ...]:
    categories = tuple(category for category, pattern in _INTENTS.items() if re.search(pattern, question))
    if "festival_guide" not in categories and re.search(r"(?<!\d)20\d{2}(?!\d)", question) and re.search(
        r"입장료|반입|반려동물|우천|이용수칙", question,
    ):
        return (*categories, "festival_guide")
    return categories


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


_EDITION_LINE = re.compile(
    r"^\*\*적용 회차:\*\*[^\n]*?\(제([1-9]\d{0,2})회, (\d{4}-\d{2}-\d{2})~(\d{4}-\d{2}-\d{2})\)", re.M
)


def _chunk_references(row: dict) -> list[EvidenceReference]:
    urls = row["chunk_source_urls"]
    if not isinstance(urls, list):
        return []
    approved = {source["url"]: source for source in (row["basis_sources"] or [])
                if isinstance(source, dict) and isinstance(source.get("url"), str)}
    references = []
    for url in dict.fromkeys(value for value in urls if isinstance(value, str)):
        source = approved.get(url)
        if source is None or not source.get("title"):
            continue
        try:
            references.append(EvidenceReference(
                title=source["title"], publisher=source.get("publisher"),
                url=_approved_url(url), checked_on=_checked_date([source]),
            ))
        except ValueError:
            continue
        if len(references) == 10:
            break
    return references


def _as_evidence(row: dict, category: str, as_of: datetime) -> Evidence | None:
    references = None
    edition = None
    if category == "festival_guide" or row["chunk_source_urls"] is not None:
        references = _chunk_references(row)
        if not references:
            return None
    if category == "festival_guide":
        edition_match = _EDITION_LINE.search(row["content"])
        starts, ends = row["edition_start"], row["edition_end"]
        number = None
        if edition_match and ends and (starts.isoformat(), ends.isoformat()) == edition_match.groups()[1:]:
            number = int(edition_match[1])
        edition = FestivalEditionEvidence(
            festival_title=row["festival_title"], edition_number=number,
            starts_on=starts, ends_on=ends,
        )
    if references:
        source_url = references[0].url
        checked = references[0].checked_on
        checked_on = checked.isoformat() if checked else None
    else:
        source_url = _approved_url(row["source_url"])
        checked_on = _checked_date(row["basis_sources"] or [])
    return Evidence(
        type="rag_document", provider="rag", ref=str(row["document_id"]),
        queried_at=as_of, title=row["title"], publisher=row["publisher"],
        authored_by=row["authored_by"], source_url=source_url,
        source_checked_on=checked_on, references=references, festival_edition=edition,
    )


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

    shortlists = {}
    try:
        with closing(sessions._service_engine().raw_connection()) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '2000ms'")
            for category in eligible:
                shortlists[category] = search_chat_candidates(
                    connection, category=category, query_vector=vectors[0], as_of=as_of,
                    embedding_model=MODEL, embedding_version=version, festival_id=festival_id,
                    app_version=app_version, max_distance=max(distance, 0.75), limit=5,
                )
    except (PostgresError, SQLAlchemyError):
        return _unavailable("RAG_SEARCH_UNAVAILABLE")
    except ValueError:
        return _unavailable("RAG_NOT_CONFIGURED")
    answers, evidence, weak_matches = [], [], []
    for category, candidates in shortlists.items():
        if not candidates:
            continue
        if candidates[0]["cosine_distance"] <= distance and (
            len(candidates) == 1 or candidates[1]["cosine_distance"] - candidates[0]["cosine_distance"] >= 0.025
        ):
            shortlists[category] = candidates[:1]
        else:
            weak_matches.append(category)

    tools = [UsedTool(tool="search_knowledge", ok=True)]
    if weak_matches:
        try:
            choices = select_relevant_candidate(
                question, {category: shortlists[category] for category in weak_matches},
                api_key=key, model=os.environ.get("OPENAI_MODEL") or "gpt-4o-mini",
            )
        except (OSError, ValueError):
            choices = {}
            tools = [UsedTool(tool="search_knowledge", ok=False, error_code="RAG_RELEVANCE_UNAVAILABLE")]

        for category in weak_matches:
            candidates = shortlists[category]
            index = choices.get(category)
            shortlists[category] = [] if index is None else candidates[index:index + 1]
    for category, candidates in shortlists.items():
        if not candidates:
            continue
        row = candidates[0]
        try:
            answer = _answer_section(question, row, category)
            source = _as_evidence(row, category, as_of) if answer else None
        except ValueError:
            continue
        if answer and source:
            evidence.append(source)
            answers.append(answer)
    return AgentResult(answer="\n\n".join(answers) or _NO_EVIDENCE,
                       evidence=evidence, used_tools=tools)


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
    resolved_from_catalog = False
    edition_fallback = AgentResult(answer=_EDITION_NEEDED)
    needs_live = bool(_LIVE.search(question))
    if "festival_guide" in categories:
        original_id = festival_id
        try:
            with closing(sessions._service_engine().raw_connection()) as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '2000ms'")
                festival_id = resolve_chat_edition(
                    connection, question=question,
                    as_of=datetime.now(ZoneInfo("Asia/Seoul")), festival_id=festival_id,
                )
        except (PostgresError, SQLAlchemyError):
            festival_id = None
            edition_fallback = _unavailable("RAG_SEARCH_UNAVAILABLE")
        if not festival_id:
            categories = tuple(category for category in categories if category != "festival_guide")
            if not categories and not needs_live:
                return edition_fallback
        elif festival_id != original_id:
            resolved_from_catalog = True
            context = job.query.context.model_copy(update={"festival_id": festival_id})
            job = replace(job, query=job.query.model_copy(update={"context": context}))

    try:
        live = festival.run(job, step) if needs_live else None
    except (HTTPError, OSError):
        live = None
    # The route queue replaces answer text to protect provider payloads and
    # addresses. Avoid delivering references to text that will be removed.
    if live and (live.route_request_id or any(
        tool.tool in ("request_return_route", "get_route_request_status") for tool in live.used_tools
    )):
        return live
    result = approved_knowledge(question, categories, festival_id) if categories else edition_fallback
    if resolved_from_catalog:
        result = result.model_copy(update={
            "selected_festival_id": festival_id,
            "used_tools": [UsedTool(tool="search_festivals", ok=True), *result.used_tools],
        })
    if live is None or live.answer is None or live.error_code:
        return result
    return live.model_copy(update={
        "answer": f"{live.answer}\n\n{result.answer}"[:12000],
        "evidence": (result.evidence + live.evidence)[:50],
        "used_tools": (result.used_tools + live.used_tools)[:50],
        "selected_festival_id": result.selected_festival_id or live.selected_festival_id,
    })
