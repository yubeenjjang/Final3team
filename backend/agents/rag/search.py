"""Search approved, currently effective festival documents with pgvector.

The caller supplies a vector from the configured embedding model. This module
only retrieves evidence; answer generation and source acceptance are separate.
"""

from __future__ import annotations

import math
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
CHAT_SEARCH_SQL = f"""
SELECT d.document_id, d.title, d.source_url, d.publisher, d.authored_by, d.basis_sources,
       d.festival_id, c.chunk_id, c.content, c.embedding <=> %(vector)s::vector AS distance
FROM public.rag_chunks AS c
JOIN public.rag_documents AS d ON d.document_id = c.document_id
LEFT JOIN public.festivals AS f ON f.festival_id = d.festival_id
WHERE d.approval_status = 'approved'
  AND d.approved_at <= %(now)s
  AND d.recheck_at > %(now)s
  AND d.effective_from <= %(now)s
  AND (d.effective_to IS NULL OR d.effective_to > %(now)s)
  AND d.authored_by IN ('team', 'source')
  AND (d.authored_by = 'source' OR jsonb_array_length(d.basis_sources) > 0)
  AND d.source_url LIKE 'https://%%'
  AND c.metadata->>'license_status' = 'verified'
  AND c.metadata->>'knowledge_category' = %(category)s
  AND d.category = %(stored_category)s
  AND (
    (%(category)s = 'festival_guide' AND f.festival_id = %(festival_id)s
      AND {PUBLIC_FESTIVAL_SQL} AND f.published_at <= %(now)s AND f.start_date IS NOT NULL
      AND c.metadata->>'event_year' = extract(year FROM f.start_date)::text
      AND c.metadata->>'edition_start_date' = f.start_date::text)
    OR (%(category)s = 'app_guide' AND d.festival_id IS NULL AND d.app_version = %(app_version)s)
    OR (%(category)s IN ('accessibility', 'festival_safety', 'companion_safety') AND d.festival_id IS NULL)
  )
  AND c.embedding_model = %(model)s AND c.embedding_version = %(version)s
  AND c.embedding <=> %(vector)s::vector <= %(max_distance)s
ORDER BY distance, c.chunk_id
LIMIT 1
"""

CHAT_CATEGORIES = {
    "festival_guide": "faq",
    "accessibility": "transport_guide",
    "festival_safety": "safety",
    "companion_safety": "safety",
    "app_guide": "app_guide",
}


def search_chat_evidence(connection, *, category, query_vector, as_of, embedding_model,
                         embedding_version, festival_id=None, app_version=None, max_distance=0.35):
    """Return the strongest publishable chunk for a classified A06 intent."""
    if len(query_vector) != 1024 or not all(math.isfinite(value) for value in query_vector):
        raise ValueError("query_vector must contain 1024 finite values")
    if not 0 < max_distance <= 1 or not embedding_version:
        raise ValueError("invalid A06 RAG retrieval configuration")
    vector = "[" + ",".join(str(value) for value in query_vector) + "]"
    with connection.cursor() as cur:
        cur.execute(CHAT_SEARCH_SQL, {
            "vector": vector, "now": as_of, "category": category,
            "stored_category": CHAT_CATEGORIES[category], "festival_id": festival_id,
            "app_version": app_version, "model": embedding_model, "version": embedding_version,
            "max_distance": max_distance,
        })
        row = cur.fetchone()
    if row is None:
        return None
    return dict(zip((
        "document_id", "title", "source_url", "publisher", "authored_by", "basis_sources",
        "festival_id", "chunk_id", "content", "cosine_distance",
    ), row, strict=True))
