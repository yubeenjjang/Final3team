"""Connect approved knowledge retrieval to the existing A06 worker."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from httpx2 import HTTPError
from psycopg import Error as PostgresError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from agents.rag.edition_info import (
    EDITION_POLICY, EDITION_SUBJECT, GENERAL_GUIDE, fields_for, is_general_admission_question, occurrence_answer,
)
from agents.rag.embedding import MODEL, embed_texts
from agents.rag.safety_question import answer_from_safety_retrieval
from agents.rag.relevance import select_relevant_candidate
from agents.rag.customer_wording import customer_wording
from agents.rag.output_guard import excerpt_allowed
from agents.rag.public_excerpt import _PUBLIC_NOTE, public_excerpt
from agents.rag.search import search_chat_candidates
from agents.safety_gate import emergency_notice
from agents.fixed_guidance import fixed_feature_guidance
from api.jobs.assistant_runner import (
    AgentResult, AgentRunner, Evidence, EvidenceReference, FestivalEditionEvidence, LicenseAttribution, RunInput, UsedTool,
)
from shared.db import session as sessions

_NO_EVIDENCE = "현재 확인된 공식 자료에서는 해당 정보를 확인하기 어렵습니다."
_UNAVAILABLE = "안내 문서를 지금 확인할 수 없어요. 잠시 후 다시 시도해 주세요."
_INTENTS = {
    "companion_safety": r"(?:처음\s*만(?:나는|날|났을)|첫\s*만남).{0,24}동행.{0,24}(?:어디(?:서|에서)|장소)|"
                        r"동행.{0,24}(?:처음|첫\s*만남).{0,24}(?:어디(?:서|에서)|장소)|"
                        r"동행.{0,32}(?:주의\s*사항|돈|송금|입금|티켓값|참가비|차를|차에|따라|몰래|촬영|협박|강요|연락|외진|신체접촉|믿고|개인정보|전화번호|집 주소|재촉|안전)|"
                        r"(?:상대(?:방)?|처음 만난).{0,32}(?:따라|몰래|촬영|송금|강요|외진|협박)|인증된 회원.{0,18}믿고|동행.{0,24}입금|"
                        r"(?:같이|함께)\s*가자는\s*사람.{0,35}(?:돈|송금|입금|보내)",
    "festival_safety": r"(?:축제(?:장)?에?\s*(?:가서|갈\s*때)|행사장).{0,16}주의\s*사항|인파|군중|낙뢰|(?:축제장|야외 축제|인파|군중|천둥|번개).{0,32}(?:몰리|밀집|잃어버|피하|대피|쓰러|천둥|번개|안전|어떻게 해야)|안전수칙|"
                       r"(?:놀이기구|회전목마).{0,25}(?:안전|주의)|온열질환|한랭질환|동상.{0,16}(?:응급|예방|대처)",
    "accessibility": r"(?:휠체어|교통약자|할머니|할아버지|임산부|수유실|유모차|부모님|유아|아기).{0,45}(?:어떻게|뭘|확인|주의|이용|이동|편의|갈 수|가려|환승)|수유실|기저귀|젖\s*먹|서울동행맵|장애인\s*콜택시",
    "app_guide": r"(?:놀다가|이 앱|앱에서).{0,32}(?:어떻게|할 수|신고|차단|저장|보관|사용)|"
                 r"관심 축제.{0,16}(?:저장|모아)|동행.{0,14}(?:모집|신고|차단).{0,16}(?:어떻게|방법)|동행.{0,14}어떻게.{0,8}(?:신고|차단)|혼잡 적은 길.{0,25}(?:이동 편한 길|차이)|축제.{0,30}찜.{0,25}(?:다시|보고|어디|저장)",
}
_DATA_PORTABILITY = re.compile(r"내보내|내보낼|내보내기|내려받|다운로드|추출|백업|엑셀|스프레드시트|\bcsv\b", re.I)
_FEATURE_QUERY = re.compile(r"방법|어떻게|할 수|기능|가능|싶어|해\s*줘|받을 수|빼\s*는 법")
_CROWD_DENSITY = re.compile(r"인파|군중|사람.{0,12}몰|관람객.{0,12}많|밀집")
_EARLY_CROWD = re.compile(r"부딪|붐비|걸음.{0,12}느려|몰리기 시작|몸.{0,8}밀착")
_CROWD_DANGER = re.compile(r"압박|호흡|숨.{0,8}(?:못|막|쉬)|넘어|갇|움직.{0,12}(?:못|않)|(?:걷|이동).{0,10}(?:못|어렵)")
_SEVERE_CROWD_SECTION = re.compile(r"군중 압박|호흡 공간|군중 속 넘어짐")
_LIVE = re.compile(r"혼잡도|날씨|기온|강수|귀갓길|귀가 경로|가는 길|축제 추천")
_SNOW_FLOWER_DISCOVERY = re.compile(r"눈꽃\s*보러.{0,18}싶.{0,18}어디(?:서|로)")
_SCHEDULE_DISCOVERY = re.compile(
    r"^\s*(?:(?:이번\s*(?:주말|주|달)|다음\s*(?:주말|주|달)|오늘|내일|모레|"
    r"올해|내년|20\d{2}년?|\d{1,2}월|전국|"
    r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)"
    r"(?:특별자치시|특별자치도|특별시|광역시|도|시)?)(?:에서|의|에)?\s*)+"
    r"(?:축제|행사|페스티벌)(?:의|들|는|가)?\s*일정"
)
_SEOUL_ACCESSIBILITY = re.compile(r"서울동행맵|(?<![가-힣])서울(?:시|특별시)?(?:에서|의|\s+(?:지하철|역사|교통|지역|장애인))")


def _asks_about_data_export(question: str) -> bool:
    return bool(_DATA_PORTABILITY.search(question) and _FEATURE_QUERY.search(question))


def classify_knowledge(question: str) -> tuple[str, ...]:
    # Exporting or downloading data is a product capability. Privacy guidance
    # can only answer when the user is asking about the risks of disclosure.
    if _asks_about_data_export(question):
        return ("app_guide",)
    categories = tuple(category for category, pattern in _INTENTS.items() if re.search(pattern, question))
    if not categories and re.search(r"날씨|기온|강수", question) and re.search(r"주의\s*사항|안전\s*수칙", question):
        return ("festival_safety",)
    return categories


def _matches_crowd_severity(question: str, candidate: dict) -> bool:
    early_crowd = (
        _CROWD_DENSITY.search(question) and _EARLY_CROWD.search(question) and not _CROWD_DANGER.search(question)
    )
    heading = candidate["content"].partition("\n")[0]
    return not (early_crowd and _SEVERE_CROWD_SECTION.search(heading))


def _festival_guide_question(question: str, festival_id: str | None) -> bool:
    return bool(
        (EDITION_SUBJECT.search(question) or festival_id)
        and (fields_for(question) or EDITION_POLICY.search(question) or GENERAL_GUIDE.search(question))
    )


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
    pdf_section = row.get("pdf_section")
    if pdf_section or category == "festival_guide" or row["chunk_source_urls"] is not None:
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
    attribution = None
    if (raw_attribution := row.get("license_attribution")) is not None:
        try:
            attribution = LicenseAttribution.model_validate(raw_attribution)
        except ValidationError:
            return None
    return Evidence(
        type="rag_document", provider="rag", ref=str(row["document_id"]),
        queried_at=as_of, title=f'{row["title"]} · {pdf_section}' if pdf_section else row["title"],
        publisher=row["publisher"],
        authored_by=row["authored_by"], source_url=source_url,
        source_checked_on=checked_on, references=references, festival_edition=edition,
        license_attribution=attribution,
    )


def _answer_section(question: str, row: dict, category: str) -> str | None:
    # Legacy PDF rows may still contain review notes after the public advice.
    # Never include unlabelled continuation lines or cross an empty public line.
    content = public_excerpt(row["content"])
    if not content or not excerpt_allowed(content, row):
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
                    app_version=app_version,
                    region="seoul" if category == "accessibility" and _SEOUL_ACCESSIBILITY.search(question) else None,
                    max_distance=max(distance, 0.75), limit=5,
                )
    except (PostgresError, SQLAlchemyError):
        return _unavailable("RAG_SEARCH_UNAVAILABLE")
    except ValueError:
        return _unavailable("RAG_NOT_CONFIGURED")
    answers, evidence = [], []
    if _asks_about_data_export(question) and "app_guide" in shortlists:
        shortlists["app_guide"] = [
            row for row in shortlists["app_guide"] if _DATA_PORTABILITY.search(row["content"])
        ]
    if "festival_safety" in shortlists:
        shortlists["festival_safety"] = [
            row for row in shortlists["festival_safety"] if _matches_crowd_severity(question, row)
        ]
    candidates = {category: rows for category, rows in shortlists.items() if rows}
    tools = [UsedTool(tool="search_knowledge", ok=True)]
    model = os.environ.get("OPENAI_MODEL") or "gpt-4o-mini"
    try:
        selected = select_relevant_candidate(
            question, candidates, api_key=key, model=model,
        ) if candidates else {}
    except (OSError, ValueError):
        return _unavailable("RAG_RELEVANCE_UNAVAILABLE")

    for category, index in selected.items():
        row = candidates[category][index]
        try:
            source = _as_evidence(row, category, as_of)
            answer = _answer_section(question, row, category) if source else None
        except ValueError:
            continue
        if answer and source:
            evidence.append(source)
            answers.append(customer_wording(answer))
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
    guidance = fixed_feature_guidance(question)
    if guidance is not None:
        from agents.user_handoff import classify_a06_message

        if classify_a06_message(question, route_request_id=job.query.context.route_request_id) == "clarify":
            return AgentResult(answer="확인할 내용을 한 가지씩 말씀해 주세요.")
        return AgentResult(answer=guidance)
    if os.environ.get("ASSISTANT_RAG_ENABLED", "").lower() != "true":
        return festival.run(job, step)
    context = job.query.context
    if context.destination is not None or context.route_request_id:
        from agents.conversation_memory import ConversationMemory
        from agents.user_handoff import prepare_user_handoff

        intent = prepare_user_handoff(
            question, ConversationMemory(festival_id=context.festival_id),
            route_request_id=context.route_request_id,
        )
        if intent is not None and intent.intent in {"route", "route_status"}:
            return festival.run(job, step)
    categories = classify_knowledge(question)
    festival_id = context.festival_id
    discovery = bool(_SNOW_FLOWER_DISCOVERY.search(question) or _SCHEDULE_DISCOVERY.search(question))
    if discovery and not categories:
        return festival.run(job, step)
    needs_live = discovery or bool(_LIVE.search(question))
    occurrence = None
    if not festival_id and not categories and is_general_admission_question(question):
        categories = ("festival_common_guide",)
    elif not discovery and _festival_guide_question(question, festival_id):
        try:
            with closing(sessions._service_engine().raw_connection()) as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '2000ms'")
                occurrence = occurrence_answer(
                    connection, question=question, now=datetime.now(ZoneInfo("Asia/Seoul")),
                    festival_id=festival_id, fields=fields_for(question), require_edition=not categories,
                )
                if occurrence is None and not categories and fields_for(question) == ("dates",):
                    return festival.run(job, step)
        except (PostgresError, SQLAlchemyError):
            occurrence = _unavailable("RAG_SEARCH_UNAVAILABLE")
        if occurrence is None and not categories:
            categories = ("festival_common_guide",)
    if occurrence is None and not categories:
        return festival.run(job, step)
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
    if live and live.selected_festival_id:
        festival_id = live.selected_festival_id
    result = occurrence or approved_knowledge(question, categories, festival_id)
    if live is None or live.answer is None or live.error_code:
        return result
    return live.model_copy(update={
        "answer": f"{live.answer}\n\n{result.answer}"[:12000],
        "evidence": (result.evidence + live.evidence)[:50],
        "used_tools": (result.used_tools + live.used_tools)[:50],
        "selected_festival_id": result.selected_festival_id or live.selected_festival_id,
    })
