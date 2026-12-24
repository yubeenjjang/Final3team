"""Search approved, currently effective festival documents with pgvector.

The caller supplies a vector from the configured embedding model. This module
only retrieves evidence; answer generation and source acceptance are separate.
"""

from __future__ import annotations

import math
import re
from datetime import datetime

from api.festival_visibility import PUBLIC_FESTIVAL_SQL


SEARCH_SQL = """
SELECT c.chunk_id, c.document_id, d.festival_id, d.source_url,
       d.publisher, d.published_at, d.effective_from, d.effective_to,
       c.content, c.embedding <=> %s::vector AS cosine_distance
FROM rag_chunks AS c
JOIN rag_documents AS d ON d.document_id = c.document_id
WHERE d.approval_status = 'approved'
  AND d.festival_id = %s
  AND (d.effective_from IS NULL OR d.effective_from <= %s::timestamptz)
  AND (d.effective_to IS NULL OR %s::timestamptz < d.effective_to)
  AND c.embedding_model = %s
  AND c.embedding_version = %s
ORDER BY c.embedding <=> %s::vector
LIMIT %s
"""


APP_GUIDE_SEARCH_SQL = """
SELECT c.chunk_id, c.document_id, d.festival_id, d.source_url,
       d.publisher, d.published_at, d.effective_from, d.effective_to,
       c.content, c.embedding <=> %s::vector AS cosine_distance,
       d.app_version
FROM rag_chunks AS c
JOIN rag_documents AS d ON d.document_id = c.document_id
WHERE d.approval_status = 'approved'
  AND d.festival_id IS NULL
  AND d.category = 'app_guide'
  AND d.app_version = %s
  AND d.effective_from <= %s::timestamptz
  AND (d.effective_to IS NULL OR %s::timestamptz < d.effective_to)
  AND c.embedding_model = %s
  AND c.embedding_version = %s
ORDER BY c.embedding <=> %s::vector
LIMIT %s
"""


COMMON_SAFETY_SEARCH_SQL = """
SELECT c.chunk_id, c.document_id, d.festival_id, d.source_url,
       d.publisher, d.published_at, d.effective_from, d.effective_to,
       c.content, c.embedding <=> %s::vector AS cosine_distance,
       d.authored_by, d.basis_sources
FROM rag_chunks AS c
JOIN rag_documents AS d ON d.document_id = c.document_id
WHERE d.approval_status = 'approved'
  AND d.festival_id IS NULL
  AND d.category = 'safety'
  AND d.authored_by IN ('source', 'team')
  AND (d.effective_from IS NULL OR d.effective_from <= %s::timestamptz)
  AND (d.effective_to IS NULL OR %s::timestamptz < d.effective_to)
  AND c.embedding_model = %s
  AND c.embedding_version = %s
ORDER BY c.embedding <=> %s::vector
LIMIT %s
"""


def search_festival_evidence(
    connection,
    *,
    festival_id: str,
    query_vector: list[float],
    as_of: datetime,
    embedding_model: str,
    embedding_version: str,
    limit: int = 5,
) -> list[dict]:
    """Return source-bearing chunks for one festival; never include pending rows."""
    if not festival_id or not isinstance(festival_id, str):
        raise ValueError("festival_id is required")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    if len(query_vector) != 1024 or not all(math.isfinite(value) for value in query_vector):
        raise ValueError("query_vector must contain 1024 finite values")
    if not embedding_model or not embedding_version:
        raise ValueError("embedding model and version are required")
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")

    vector = "[" + ",".join(str(value) for value in query_vector) + "]"
    with connection.cursor() as cur:
        cur.execute(
            SEARCH_SQL,
            (vector, festival_id, as_of, as_of, embedding_model, embedding_version, vector, limit),
        )
        rows = cur.fetchall()
    return [
        {
            "chunk_id": str(row[0]),
            "document_id": str(row[1]),
            "festival_id": row[2],
            "source_url": row[3],
            "publisher": row[4],
            "published_at": row[5],
            "effective_from": row[6],
            "effective_to": row[7],
            "content": row[8],
            "cosine_distance": float(row[9]),
        }
        for row in rows
    ]


def search_app_guide_evidence(
    connection,
    *,
    app_version: str,
    query_vector: list[float],
    as_of: datetime,
    embedding_model: str,
    embedding_version: str,
    limit: int = 5,
) -> list[dict]:
    """Return only approved app guides effective for the server's app version."""
    if not isinstance(app_version, str) or not app_version.strip():
        raise ValueError("app_version is required")
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    if len(query_vector) != 1024 or not all(math.isfinite(value) for value in query_vector):
        raise ValueError("query_vector must contain 1024 finite values")
    if not embedding_model or not embedding_version:
        raise ValueError("embedding model and version are required")
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")

    vector = "[" + ",".join(str(value) for value in query_vector) + "]"
    with connection.cursor() as cur:
        cur.execute(
            APP_GUIDE_SEARCH_SQL,
            (vector, app_version, as_of, as_of, embedding_model, embedding_version, vector, limit),
        )
        rows = cur.fetchall()
    return [
        {
            "chunk_id": str(row[0]),
            "document_id": str(row[1]),
            "festival_id": row[2],
            "source_url": row[3],
            "publisher": row[4],
            "published_at": row[5],
            "effective_from": row[6],
            "effective_to": row[7],
            "content": row[8],
            "cosine_distance": float(row[9]),
            "app_version": row[10],
        }
        for row in rows
    ]


def search_common_safety_evidence(
    connection, *, query_vector: list[float], as_of: datetime,
    embedding_model: str, embedding_version: str, limit: int = 5,
) -> list[dict]:
    """Return effective, approved common safety chunks and their provenance."""
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    if len(query_vector) != 1024 or not all(math.isfinite(value) for value in query_vector):
        raise ValueError("query_vector must contain 1024 finite values")
    if not embedding_model or not embedding_version:
        raise ValueError("embedding model and version are required")
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")

    vector = "[" + ",".join(str(value) for value in query_vector) + "]"
    with connection.cursor() as cur:
        cur.execute(COMMON_SAFETY_SEARCH_SQL, (
            vector, as_of, as_of, embedding_model, embedding_version, vector, limit,
        ))
        rows = cur.fetchall()
    return [{
        "chunk_id": str(row[0]), "document_id": str(row[1]),
        "festival_id": row[2], "source_url": row[3], "publisher": row[4],
        "published_at": row[5], "effective_from": row[6],
        "effective_to": row[7], "content": row[8],
        "cosine_distance": float(row[9]), "authored_by": row[10],
        "basis_sources": row[11],
    } for row in rows]


# Reuse the pgvector ranking from the Festival/app/common search paths while
# applying the more restrictive publication contract for A06 knowledge packs.
_CHAT_SEARCH_SQL = """
SELECT d.document_id, d.title, d.source_url, d.publisher, d.authored_by, d.basis_sources,
       d.festival_id, c.chunk_id, c.content, c.embedding <=> %(vector)s::vector AS distance,
       c.metadata->'source_urls', f.title, f.start_date, f.end_date,
       c.metadata->>'section_id', c.metadata->>'pdf_section',
       c.metadata->>'local_review_pack',
       CASE WHEN c.metadata->>'license_status' = 'verified' THEN c.metadata->'license_attribution' END
FROM public.rag_chunks AS c
JOIN public.rag_documents AS d ON d.document_id = c.document_id
LEFT JOIN public.festivals AS f ON f.festival_id = d.festival_id
WHERE {publication_filter}
  AND d.effective_from <= %(now)s
  AND (d.effective_to IS NULL OR d.effective_to > %(now)s)
  AND d.authored_by IN ('team', 'source')
  AND (d.authored_by = 'source' OR jsonb_array_length(d.basis_sources) > 0)
  AND d.source_url LIKE 'https://%%'
  AND c.metadata->>'knowledge_category' = %(category)s
  AND d.category = %(stored_category)s
  AND (c.metadata->>'region' IS NULL OR c.metadata->>'region' = %(region)s)
  AND (
    (%(category)s = 'festival_guide' AND f.festival_id = %(festival_id)s
      AND {PUBLIC_FESTIVAL_SQL} AND f.published_at <= %(now)s AND f.start_date IS NOT NULL
      AND c.metadata->>'event_year' = extract(year FROM f.start_date)::text
      AND c.metadata->>'edition_start_date' = f.start_date::text)
    OR (%(category)s = 'festival_common_guide' AND d.festival_id IS NULL
      AND c.metadata->>'scope' = 'global')
    OR (%(category)s = 'app_guide' AND d.festival_id IS NULL AND d.app_version = %(app_version)s)
    OR (%(category)s IN ('accessibility', 'festival_safety', 'companion_safety') AND d.festival_id IS NULL)
  )
  AND c.embedding_model = %(model)s AND c.embedding_version = %(version)s
  AND c.embedding <=> %(vector)s::vector <= %(max_distance)s
ORDER BY distance, c.chunk_id
LIMIT %(limit)s
"""

CHAT_SEARCH_SQL = _CHAT_SEARCH_SQL.format(
    publication_filter="""d.approval_status = 'approved'
      AND d.approved_at <= %(now)s AND d.recheck_at > %(now)s
      AND c.metadata->>'license_status' = 'verified'
      AND COALESCE(c.metadata->>'section_approval_status', 'approved') = 'approved'
      AND NOT EXISTS (
          SELECT 1
          FROM public.rag_documents AS replacement
          JOIN public.rag_chunks AS replacement_chunk
            ON replacement_chunk.document_id = replacement.document_id
          WHERE replacement.approval_status = 'approved'
            AND replacement.approved_at <= %(now)s AND replacement.recheck_at > %(now)s
            AND replacement.effective_from <= %(now)s
            AND (replacement.effective_to IS NULL OR replacement.effective_to > %(now)s)
            AND replacement.authored_by IN ('team', 'source')
            AND (replacement.authored_by = 'source' OR jsonb_array_length(replacement.basis_sources) > 0)
            AND replacement.source_url LIKE 'https://%%'
            AND replacement.category = d.category
            AND replacement.festival_id IS NOT DISTINCT FROM d.festival_id
            AND replacement.app_version IS NOT DISTINCT FROM d.app_version
            AND replacement_chunk.embedding_model = c.embedding_model
            AND replacement_chunk.embedding_version = c.embedding_version
            AND replacement_chunk.metadata->>'knowledge_category' = %(category)s
            AND (replacement_chunk.metadata->>'region' IS NULL
                 OR replacement_chunk.metadata->>'region' = %(region)s)
            AND (%(category)s <> 'festival_common_guide'
                 OR replacement_chunk.metadata->>'scope' = 'global')
            AND (%(category)s <> 'festival_guide' OR (
                replacement_chunk.metadata->>'event_year' = extract(year FROM f.start_date)::text
                AND replacement_chunk.metadata->>'edition_start_date' = f.start_date::text
            ))
            AND replacement_chunk.metadata->>'license_status' = 'verified'
            AND COALESCE(replacement_chunk.metadata->>'section_approval_status', 'approved') = 'approved'
            AND replacement_chunk.metadata->'supersedes' @> jsonb_build_array(d.doc_key)
            AND replacement_chunk.metadata->'retired_section_ids' @> jsonb_build_array(c.metadata->>'section_id')
      )""",
    PUBLIC_FESTIVAL_SQL=PUBLIC_FESTIVAL_SQL,
)

_CHAT_REVIEW_SEARCH_SQL = _CHAT_SEARCH_SQL.format(
    publication_filter="""d.approval_status = 'pending'
      AND d.festival_id IS NULL AND d.authored_by = 'team'
      AND c.metadata->>'license_status' = 'pending_review'
      AND c.metadata->>'local_review_pack' = %(local_review_pack)s
      AND COALESCE(c.metadata->>'section_approval_status', 'pending') = 'pending'""",
    PUBLIC_FESTIVAL_SQL=PUBLIC_FESTIVAL_SQL,
)


CHAT_CATEGORIES = {
    "festival_guide": "faq",
    "festival_common_guide": "faq",
    "accessibility": "transport_guide",
    "festival_safety": "safety",
    "companion_safety": "safety",
    "app_guide": "app_guide",
}


CATALOG_EDITION_SQL = f"""
WITH catalog AS (
    SELECT f.festival_id, f.start_date,
           lower(regexp_replace(
               regexp_replace(f.title,
                   '^[[:space:]]*20[0-9][0-9]년?[[:space:]]*|[[:space:]]+20[0-9][0-9]년?[[:space:]]*$',
                   '', 'g'),
               '[^a-zA-Z0-9가-힣]', '', 'g')) AS name
    FROM public.festivals AS f
    WHERE {PUBLIC_FESTIVAL_SQL}
      AND f.published_at <= %(now)s AND f.start_date IS NOT NULL
), candidates AS (
    SELECT festival_id, start_date, name,
           length(name) >= 3 AND strpos(%(question)s, name) > 0 AS mentioned
    FROM catalog
)
SELECT festival_id, start_date, name, mentioned
FROM candidates
WHERE mentioned OR festival_id = %(selected)s
"""

_EXPLICIT_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_RELATIVE_YEAR = re.compile(
    r"(?<![가-힣])(?:재작년|작년|올해|금년|내년)(?=(?:에도|에는|에|의|도|은|는|부터|까지)?(?:[^가-힣]|$))"
)
_EVENT_SUBJECT = re.compile(r"축제|행사|마켓|박람회|페스티벌")
_CURRENT_SELECTION = re.compile(
    r"(?<![가-힣a-zA-Z0-9])(?:이|그|해당|선택한)\s*(?:축제|행사|마켓|박람회|페스티벌)|"
    r"(?<![가-힣a-zA-Z0-9])여기(?:는|서|에|의)?(?=[^가-힣]|$)"
)
_BARE_EVENT_SUBJECT = re.compile(
    r"^\s*(?:(?:20\d{2}년?|재작년|작년|올해|금년|내년)\s+)?"
    r"(?:축제|행사)장?(?=\s|[?!.]|어디|(?:은|는|이|가|의|에|도|를|을)(?:\s|$))"
)
_YEAR_OFFSETS = {"재작년": -2, "작년": -1, "올해": 0, "금년": 0, "내년": 1}


def resolve_chat_edition(connection, *, question: str, as_of: datetime,
                         festival_id: str | None) -> str | None:
    """Resolve one published catalog occurrence without guessing between names or years."""
    years = {int(year) for year in _EXPLICIT_YEAR.findall(question)}
    if not years:
        years = {as_of.year + _YEAR_OFFSETS[word] for word in _RELATIVE_YEAR.findall(question)}
    if len(years) > 1:
        return None
    year = next(iter(years), None)
    compact_question = re.sub(r"[^a-z0-9가-힣]", "", question.casefold())
    with connection.cursor() as cursor:
        cursor.execute(CATALOG_EDITION_SQL, {
            "question": compact_question, "now": as_of, "selected": festival_id,
        })
        candidates = cursor.fetchall()

    names = {name for _, _, name, mentioned in candidates if mentioned}
    # An official short name can appear inside a more specific festival name.
    names = {name for name in names if not any(name != other and name in other for other in names)}
    if len(names) > 1:
        return None
    if names:
        matches = [ident for ident, starts, name, _ in candidates
                   if name in names and (year is None or starts.year == year)]
        if festival_id in matches:
            return festival_id
        return matches[0] if len(matches) == 1 else None
    # A selected event is conversational context, not an alias for an unknown
    # named event. Only explicit current references or subject-free follow-ups
    # may inherit it when no catalogue title was matched. A bare initial
    # "festival/event" is also a generic reference, not a new event name.
    remaining = _CURRENT_SELECTION.sub("", question)
    bare_subject = _BARE_EVENT_SUBJECT.match(remaining)
    if bare_subject:
        remaining = remaining[bare_subject.end():]
    if _EVENT_SUBJECT.search(remaining):
        return None
    if year is not None and not (_CURRENT_SELECTION.search(question) or bare_subject):
        return None
    return next((ident for ident, starts, _, _ in candidates
                 if ident == festival_id and (year is None or starts.year == year)), None)


def search_chat_evidence(connection, *, category, query_vector, as_of, embedding_model,
                         embedding_version, festival_id=None, app_version=None, max_distance=0.35):
    """Return the strongest publishable chunk for a classified A06 intent."""
    candidates = search_chat_candidates(
        connection, category=category, query_vector=query_vector, as_of=as_of,
        embedding_model=embedding_model, embedding_version=embedding_version,
        festival_id=festival_id, app_version=app_version, max_distance=max_distance, limit=1,
    )
    return candidates[0] if candidates else None


def search_chat_candidates(connection, *, category, query_vector, as_of, embedding_model,
                           embedding_version, festival_id=None, app_version=None, region=None,
                           max_distance=0.35, limit=5):
    """Shortlist publishable chunks for a single approved scope."""
    return _search_chat_candidates(
        connection, CHAT_SEARCH_SQL, category=category, query_vector=query_vector,
        as_of=as_of, embedding_model=embedding_model, embedding_version=embedding_version,
        festival_id=festival_id, app_version=app_version, region=region,
        max_distance=max_distance, limit=limit,
    )


def search_chat_review_candidates(connection, *, review_pack: str, **search_options):
    """Shortlist pending chunks for an internal reviewer with a trusted DB connection."""
    if not review_pack.strip():
        raise ValueError("review_pack is required")
    return _search_chat_candidates(
        connection, _CHAT_REVIEW_SEARCH_SQL, local_review_pack=review_pack.strip(), **search_options,
    )


def _search_chat_candidates(connection, sql, *, category, query_vector, as_of, embedding_model,
                            embedding_version, festival_id=None, app_version=None, region=None,
                            max_distance=0.35, limit=5, local_review_pack=None):
    if len(query_vector) != 1024 or not all(math.isfinite(value) for value in query_vector):
        raise ValueError("query_vector must contain 1024 finite values")
    if not 0 < max_distance <= 1 or not embedding_version or not 1 <= limit <= 10:
        raise ValueError("invalid A06 RAG retrieval configuration")
    vector = "[" + ",".join(str(value) for value in query_vector) + "]"
    with connection.cursor() as cur:
        cur.execute(sql, {
            "vector": vector, "now": as_of, "category": category,
            "stored_category": CHAT_CATEGORIES[category], "festival_id": festival_id,
            "app_version": app_version, "region": region,
            "model": embedding_model, "version": embedding_version,
            "max_distance": max_distance, "limit": limit, "local_review_pack": local_review_pack,
        })
        rows = cur.fetchall()
    columns = (
        "document_id", "title", "source_url", "publisher", "authored_by", "basis_sources",
        "festival_id", "chunk_id", "content", "cosine_distance",
        "chunk_source_urls", "festival_title", "edition_start", "edition_end",
        "section_id", "pdf_section", "local_review_pack", "license_attribution",
    )
    return [dict(zip(columns, row, strict=True)) for row in rows]
