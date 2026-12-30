"""Answer occurrence-specific questions from the published festival catalogue."""

import os
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

from agents.rag.relevance import select_relevant_candidate
from agents.rag.search import resolve_chat_edition
from api.festival_visibility import PUBLIC_FESTIVAL_SQL
from api.jobs.assistant_runner import AgentResult, Evidence, FestivalEditionEvidence, UsedTool

# Only structured fields with a defined meaning can answer factual questions here.
EDITION_FIELDS = {
    "fee": r"입장\s*(?:료|비|요금)|관람\s*(?:료|비|요금)|무료|유료|돈\s*(?:내|들)",
    "dates": (r"개최\s*기간|일정|언제.{0,10}(?:열|시작|끝|개최)|"
              r"언제\s*(?:어디(?:에서|서)\s*)?(?:하(?:고|는지|나요|죠|니|지)|해(?:요)?(?=$|[\s,.!?]))|"
              r"(?:시작|종료|마감)\s*(?:일자|날짜)"),
    "round": r"개최\s*회차|몇\s*회",
    "venue": (r"어디(?:에서|서)\s*(?:열|해|하(?:고|는지|나요|죠|니|지)|개최)|장소|주소|"
              r"(?:축제|행사)장(?:은|는|이|가)?\s*어디(?:야|예요|에요|인가요|에\s*있(?:어|어요|나요))"),
}
EDITION_POLICY = re.compile(
    r"반려|강아지|반입|예약|예매|취소|환불|편의시설|수유실|엘리베이터|운영\s*(?:시간|여부)|"
    r"몇\s*시|프로그램|우천|외부 음식|주차|할인|체험|유의사항|주의사항|이용\s*수칙|운영\s*규칙|준비물"
)
GENERAL_GUIDE = re.compile(
    r"보통|일반적으로|공통|축제(?:마다|별로)|(?:확인|찾아보는|알아보는)\s*(?:방법|법)|"
    r"(?:무료|유료|야외|실내)\s*(?:축제|행사)(?:도|는|에서)?\s+|"
    r"축제를?\s*(?:갈 때|가기 전|방문|예매하기 전)|축제\s*(?:예매|입장|체험)\s*(?:전|할 때|하려면)|"
    r"^(?:축제|행사)(?:는|에서|에|의|도)?\s+(?:입장|예매|무료|반려|강아지|예약|준비|우천)"
)
_GENERAL_ADMISSION = re.compile(
    r"^[\s\"“]*(?:(?:무료|공짜)(?:로)?\s*입장(?:할\s*수\s*있는|하는|이\s*가능한)\s*(?:축제|행사)|"
    r"입장(?:료|비|은|이|는)?\s*(?:는|가|이)?\s*(?:무료|공짜)|"
    r"(?:축제|행사)\s*입장(?:료|비|요금))"
)
_PROGRAM_FEE = re.compile(
    r"(?:체험|프로그램).{0,24}(?:유료|비용|요금|결제|내야|내나요|따로|별도)|"
    r"(?:체험|프로그램)\s*비"
)
NAMES_WITH_YEAR = re.compile(r"(?<!\d)20\d{2}(?!\d)|(?:올해|내년|작년|재작년)\s*")
EDITION_SUBJECT = re.compile(r"(?:축제|행사|마켓|박람회|페스티벌)|(?<!\d)20\d{2}(?!\d)")
CURRENT_SUBJECT = re.compile(r"^(?:이|그|해당)\s*(?:축제|행사|마켓)|^여기(?:는|서|에|의)?\s")
_NO_EVIDENCE = "현재 확인된 공식 자료에서는 해당 정보를 확인하기 어렵습니다."
_EDITION_NEEDED = "어느 축제 회차인지 확인하기 어려워요. 축제 이름과 개최 연도를 알려 주세요."
_TOURAPI_PUBLIC_GUIDE = "https://www.data.go.kr/data/15101578/openapi.do"


def is_general_admission_question(question: str) -> bool:
    return bool(
        not NAMES_WITH_YEAR.search(question)
        and _GENERAL_ADMISSION.search(question)
        and _PROGRAM_FEE.search(question)
    )


def fields_for(question: str) -> tuple[str, ...]:
    return tuple(field for field, pattern in EDITION_FIELDS.items() if re.search(pattern, question))


def _official_url(value: str | None) -> bool:
    try:
        source = urlsplit(value or "")
    except ValueError:
        return False
    return bool(source.scheme == "https" and source.hostname and not source.username and not source.password)


def _registered_dates(connection, *, chosen, title, starts, ends, now, edition):
    """Use traceable public collection dates only; never relax fee/venue rules."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT s.source_id, d.name, d.provider_org, s.source_url, s.fetched_at,
                   f.source_updated_at, d.status,
                   EXISTS (
                       SELECT 1 FROM public.festival_review_queue q
                       WHERE q.festival_id = f.festival_id AND q.approval_status = 'pending'
                         AND q.reason IN ('conflict', 'date_unclear')
                   ) OR EXISTS (
                       SELECT 1 FROM (
                           SELECT DISTINCT ON (h.field) h.actor, h.source_id, h.changed_at
                           FROM public.festival_change_history h
                           WHERE h.festival_id = f.festival_id
                             AND h.field IN ('start_date', 'end_date')
                           ORDER BY h.field, h.changed_at DESC, h.change_id DESC
                       ) latest
                       WHERE latest.actor <> 'ingestion' OR latest.source_id IS DISTINCT FROM s.source_id
                          OR latest.changed_at > s.fetched_at
                   ) AS uncertain, s.source_item_id
            FROM public.festivals f
            JOIN public.festival_sources s ON s.festival_id = f.festival_id
            JOIN public.data_sources d ON d.source_id = s.source_id
            WHERE f.festival_id = %(id)s AND s.source_item_id <> '' AND s.raw_checksum <> ''
            ORDER BY s.source_id, s.source_item_id
        """, {"id": chosen})
        sources = cursor.fetchall()
    # Multiple collection records have no per-source date values here, so do
    # not assume agreement or arbitrarily attribute dates to the first source.
    if len(sources) != 1 or len(sources[0]) != 9:
        return None
    ident, name, publisher, url, fetched, updated, status, uncertain, item_id = sources[0]
    hosts = {"tourapi": {"apis.data.go.kr", "www.data.go.kr", "data.go.kr"},
             "seoul_culture": {"culture.seoul.go.kr", "data.seoul.go.kr"}}
    if ident not in hosts or status != "verified" or uncertain is not False:
        return None
    # TourAPI's regular importer stores source_id/content ID/checksum/time but
    # leaves source_url NULL. Provenance is that stored record, not a made-up
    # event homepage. Display the public dataset guide instead of a keyed API.
    if not isinstance(item_id, str) or not item_id.strip():
        return None
    if url is not None and not isinstance(url, str):
        return None
    url = (url or "").strip()
    if url:
        if not _official_url(url):
            return None
        parsed = urlsplit(url)
        if parsed.hostname not in hosts[ident] or parsed.netloc != parsed.hostname or parsed.fragment or any(
            re.search(r"key|token|secret|auth|password", key, re.I) for key, _ in parse_qsl(parsed.query)
        ):
            return None
    if ident == "tourapi":
        if not re.fullmatch(r"[1-9][0-9]{0,19}", item_id):
            return None
        url = _TOURAPI_PUBLIC_GUIDE
    elif not url:
        return None
    if not name or not publisher or not isinstance(fetched, datetime) or fetched.utcoffset() is None or fetched > now:
        return None
    if not starts or (ends is not None and ends < starts):
        return None
    if updated is not None and (
        not isinstance(updated, datetime) or updated.utcoffset() is None or updated > fetched
    ):
        return None
    stamp = fetched.astimezone(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
    text = f"등록 정보 기준 개최 기간은 {starts}부터 {ends}까지입니다." if ends else f"등록 정보 기준 개최 시작일은 {starts}입니다. 종료일은 확인하기 어렵습니다."
    text += f"\n수집 출처: {publisher} · {name}"
    if ident == "tourapi":
        text += f"\n원본 콘텐츠 번호: {item_id}\n출처 안내 페이지(개별 행사 원문 아님): {url}"
    else:
        text += f"\n출처 링크: {url}"
    text += f"\n수집 확인 시각: {stamp}"
    if updated is not None:
        text += f"\n원본 갱신 시각: {updated.astimezone(ZoneInfo('Asia/Seoul')).isoformat(timespec='seconds')}"
    text += "\n일정은 변경될 수 있으므로 방문 전 주최 측의 최신 안내를 확인해 주세요."
    return text, Evidence(
        type="festival_catalog", provider="festival_db", ref=chosen, queried_at=now,
        title=f"{title} 등록 일정 · {name}", publisher=publisher, authored_by="source",
        source_url=url, source_checked_on=fetched.date().isoformat(), festival_edition=edition,
    )


def _find_notice(connection, *, festival_id: str, now: datetime, question: str):
    """Select a directly applicable notice from the requested occurrence only."""
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        return None
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT notice_id, title, content, source_url
            FROM public.official_notices
            WHERE festival_id = %(id)s AND type = 'operation' AND approval_status = 'approved'
              AND (published_at IS NULL OR published_at <= %(now)s)
              AND (effective_from IS NULL OR effective_from <= %(now)s)
              AND (effective_to IS NULL OR effective_to > %(now)s)
              AND (ended_at IS NULL OR ended_at > %(now)s)
              AND source_url LIKE 'https://%%'
            ORDER BY published_at DESC NULLS LAST, created_at DESC, notice_id
            LIMIT 5
        """, {"id": festival_id, "now": now})
        notices = [row for row in cursor.fetchall() if _official_url(row[3]) and row[2].strip()]
    if not notices:
        return None
    candidates = [{"content": f"{title}\n{body}", "source_url": url} for _, title, body, url in notices]
    try:
        choices = select_relevant_candidate(
            question, {"official_notice": candidates}, api_key=key,
            model=os.environ.get("OPENAI_MODEL") or "gpt-4o-mini",
        )
    except (OSError, ValueError):
        return None
    return notices[choices["official_notice"]] if "official_notice" in choices else None


def occurrence_answer(connection, *, question: str, now: datetime,
                      festival_id: str | None, fields: tuple[str, ...], require_edition: bool) -> AgentResult | None:
    chosen = resolve_chat_edition(connection, question=question, as_of=now, festival_id=festival_id)
    if chosen is None:
        # A schedule-only query without a resolved occurrence can discover
        # festivals. Do not invent an occurrence or inherit an unrelated one.
        if fields == ("dates",) and not CURRENT_SUBJECT.search(question) and not EDITION_POLICY.search(question):
            return None
        if CURRENT_SUBJECT.search(question) or NAMES_WITH_YEAR.search(question) or (
            require_edition and EDITION_SUBJECT.search(question) and not GENERAL_GUIDE.search(question)
        ):
            return AgentResult(answer=_EDITION_NEEDED)
        return None
    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT f.title, f.start_date, f.end_date, f.admission_fee_text,
                   f.venue_name, f.official_url, f.summary
            FROM public.festivals AS f
            WHERE {PUBLIC_FESTIVAL_SQL} AND f.festival_id = %(id)s
              AND f.published_at <= %(now)s AND f.start_date IS NOT NULL
        """, {"id": chosen, "now": now})
        row = cursor.fetchone()
    if row is None:
        return AgentResult(answer=_NO_EVIDENCE)

    title, starts, ends, fee, venue, official_url, summary = row
    explicit_number = re.match(r"^제\s*([1-9]\d{0,2})\s*회(?!\d)", title)
    summary_numbers = set(re.findall(r"(?<!\d)([1-9]\d{0,2})\s*회(?:차)?(?:를|을)\s*맞이", summary or ""))
    number = int(explicit_number[1]) if explicit_number else (
        int(next(iter(summary_numbers))) if len(summary_numbers) == 1 else None
    )
    has_official_source = _official_url(official_url)
    facts = []
    if has_official_source:
        if "fee" in fields and fee and not re.search(r"미정|문의|미확인|정보\s*없", fee):
            facts.append(f"공식 안내에 표시된 입장료는 {fee.strip()}입니다.")
        if "dates" in fields:
            facts.append(f"개최 기간은 {starts}부터 {ends}까지입니다." if ends else f"개최 시작일은 {starts}입니다.")
        if "round" in fields and number:
            facts.append(f"제{number}회입니다.")
        if "venue" in fields and venue:
            facts.append(f"공식 안내에 표시된 행사 장소는 {venue}입니다.")
    edition = FestivalEditionEvidence(festival_title=title, edition_number=number, starts_on=starts, ends_on=ends)
    evidence = []
    if facts:
        evidence.append(Evidence(
            type="festival_catalog", provider="festival_db", ref=chosen, queried_at=now,
            title=f"{title} 공식 개최 안내", authored_by="source", source_url=official_url,
            festival_edition=edition,
        ))
    if not has_official_source and "dates" in fields:
        registered = _registered_dates(
            connection, chosen=chosen, title=title, starts=starts, ends=ends, now=now, edition=edition,
        )
        if registered is not None:
            text, source = registered
            facts.append(text)
            evidence.append(source)
    if len(facts) < len(fields) or not fields or EDITION_POLICY.search(question):
        notice = _find_notice(connection, festival_id=chosen, now=now, question=question)
        if notice:
            ident, notice_title, body, url = notice
            facts.append(body.strip()[:1700])
            evidence.append(Evidence(
                type="festival_notice", provider="festival_db", ref=ident, queried_at=now,
                title=notice_title, authored_by="source", source_url=url,
                festival_edition=edition if not evidence else None,
            ))
        else:
            facts.append(_NO_EVIDENCE)
    return AgentResult(answer="\n".join(facts), selected_festival_id=chosen, evidence=evidence,
                       used_tools=[UsedTool(tool="search_festivals", ok=True)])
