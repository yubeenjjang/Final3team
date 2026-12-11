"""Prepare and store a manually reviewed festival source as pending RAG data.

This module never approves a document or fetches an arbitrary URL. A separate
administrator review must set approval_status before search can return it.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import re
import uuid
from datetime import datetime
from collections.abc import Mapping
from urllib.parse import urlparse


CATEGORIES = {"operation_notice", "safety", "transport_guide", "faq", "tip", "app_guide"}
DOC_KEY = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def prepare_provenance(doc_key: str | None,
                       basis_sources: list[Mapping[str, str]] | None
                       ) -> tuple[str | None, list[dict[str, str]] | None, datetime | None]:
    """Validate team-document provenance and take the earliest review deadline."""
    if doc_key is not None and not DOC_KEY.fullmatch(doc_key):
        raise ValueError("doc_key must use lowercase letters, digits and hyphens")
    if basis_sources is None:
        return doc_key, None, None
    if not isinstance(basis_sources, list):
        raise ValueError("basis_sources must be a list")
    checked: list[dict[str, str]] = []
    deadlines: list[datetime] = []
    for item in basis_sources:
        if not isinstance(item, Mapping) or set(item) != {
            "title", "publisher", "url", "checked_at", "recheck_at"
        } or any(not isinstance(value, str) or not value.strip()
                 for value in item.values()):
            raise ValueError("invalid basis source")
        parsed = urlparse(item["url"])
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("basis source URL must be HTTPS")
        try:
            ip = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            ip = None
        if parsed.hostname == "localhost" or (ip is not None and not ip.is_global):
            raise ValueError("basis source URL must be public")
        try:
            checked_at = datetime.fromisoformat(item["checked_at"])
            recheck_at = datetime.fromisoformat(item["recheck_at"])
        except ValueError as exc:
            raise ValueError("invalid basis source date") from exc
        if any(value.tzinfo is None or value.utcoffset() is None
               for value in (checked_at, recheck_at)) or recheck_at < checked_at:
            raise ValueError("invalid basis source review period")
        checked.append(dict(item))
        deadlines.append(recheck_at)
    return doc_key, checked, min(deadlines) if deadlines else None


def chunk_sections(title: str, sections: list[tuple[str, str]], *, size: int = 500, overlap: int = 50) -> list[str]:
    """Keep short titled items intact; split only items longer than size."""
    if not title.strip() or not sections:
        raise ValueError("title and at least one section are required")
    if size < 100 or not 0 <= overlap < size:
        raise ValueError("invalid chunk size or overlap")
    chunks: list[str] = []
    for heading, body in sections:
        heading, body = heading.strip(), body.strip()
        if not heading or not body:
            raise ValueError("each section needs a heading and content")
        prefix = f"{title.strip()} / {heading}: "
        if len(prefix) >= size:
            raise ValueError("title and section heading are too long")
        capacity = size - len(prefix)
        if len(body) <= capacity:
            chunks.append(prefix + body)
            continue
        if overlap >= capacity:
            raise ValueError("overlap leaves no room for new content")
        step = capacity - overlap
        for start in range(0, len(body), step):
            chunks.append(prefix + body[start:start + capacity])
            if start + capacity >= len(body):
                break
    return chunks


def store_pending_document(
    connection,
    *,
    festival_id: str | None,
    title: str,
    category: str,
    source_url: str,
    publisher: str | None,
    published_at: datetime | None,
    effective_from: datetime | None,
    effective_to: datetime | None,
    collected_at: datetime,
    chunks: list[str],
    embeddings: list[list[float]],
    embedding_model: str,
    embedding_version: str,
    doc_key: str | None = None,
    basis_sources: list[Mapping[str, str]] | None = None,
    authored_by: str = "source",
    app_version: str | None = None,
    chunk_metadata: list[Mapping] | None = None,
) -> tuple[str, bool]:
    """Insert pending metadata and vectors atomically; return (ID, inserted)."""
    parsed = urlparse(source_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("source_url must be a public HTTPS URL without credentials")
    if parsed.hostname == "localhost":
        raise ValueError("source_url must not point to localhost")
    try:
        source_ip = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        source_ip = None
    if source_ip is not None and not source_ip.is_global:
        raise ValueError("source_url must not point to a private address")
    if not title.strip() or category not in CATEGORIES:
        raise ValueError("title and supported category are required")
    common_faq = category == "faq" and bool(chunk_metadata) and all(
        isinstance(item, Mapping) and item.get("scope") == "global"
        and item.get("knowledge_category") == "festival_common_guide"
        for item in chunk_metadata
    )
    if not festival_id and category not in {"safety", "app_guide", "transport_guide"} and not common_faq:
        raise ValueError("festival ID is required for this category")
    if category == "app_guide" and (festival_id is not None or not app_version or
                                     effective_from is None):
        raise ValueError("app_guide requires app_version, deployment effective_from, and no festival ID")
    if authored_by not in {"source", "team", "llm_draft"}:
        raise ValueError("invalid document author")
    doc_key, basis_sources, recheck_at = prepare_provenance(doc_key, basis_sources)
    if not chunks or len(chunks) != len(embeddings) or any(not part.strip() for part in chunks):
        raise ValueError("each chunk requires one embedding")
    if chunk_metadata is not None and (
        len(chunk_metadata) != len(chunks) or any(not isinstance(item, Mapping) for item in chunk_metadata)
    ):
        raise ValueError("each chunk requires a metadata object")
    if not embedding_model or not embedding_version:
        raise ValueError("embedding model and version are required")
    for timestamp in (published_at, effective_from, effective_to, collected_at):
        if timestamp is not None and (timestamp.tzinfo is None or timestamp.utcoffset() is None):
            raise ValueError("all supplied timestamps must include a timezone")
    if effective_from and effective_to and effective_from >= effective_to:
        raise ValueError("effective_to must be later than effective_from")
    if any(len(vector) != 1024 or not all(math.isfinite(value) for value in vector) for vector in embeddings):
        raise ValueError("each embedding must contain 1024 finite values")

    checksum_source = {
        "title": title.strip(),
        "category": category,
        "chunks": chunks,
        "published_at": published_at.isoformat() if published_at else None,
        "effective_from": effective_from.isoformat() if effective_from else None,
        "effective_to": effective_to.isoformat() if effective_to else None,
        "doc_key": doc_key,
        "basis_sources": basis_sources,
        "app_version": app_version,
    }
    if chunk_metadata is not None:
        checksum_source["chunk_metadata"] = list(chunk_metadata)
    checksum = hashlib.sha256(json.dumps(checksum_source, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    document_id = str(uuid.uuid4())
    with connection.transaction():
        with connection.cursor() as cur:
            if festival_id is not None:
                cur.execute("SELECT 1 FROM festivals WHERE festival_id = %s", (festival_id,))
                if cur.fetchone() is None:
                    raise ValueError("festival_id is not present in the catalog")
            cur.execute("""
                INSERT INTO rag_documents (
                    document_id, festival_id, title, category, source_url, publisher,
                    published_at, effective_from, effective_to, collected_at,
                    approval_status, checksum, doc_key, basis_sources, recheck_at,
                    authored_by, app_version
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s,
                    %s, %s::jsonb, %s, %s, %s
                ) ON CONFLICT (source_url, checksum) DO NOTHING
                RETURNING document_id
            """, (
                document_id, festival_id, title.strip(), category, source_url, publisher,
                published_at, effective_from, effective_to, collected_at, checksum,
                doc_key, json.dumps(basis_sources) if basis_sources is not None else None,
                recheck_at, authored_by, app_version,
            ))
            inserted = cur.fetchone()
            if inserted is None:
                cur.execute(
                    "SELECT document_id, festival_id FROM rag_documents WHERE source_url = %s AND checksum = %s",
                    (source_url, checksum),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise RuntimeError("duplicate document could not be found")
                if existing[1] != festival_id:
                    raise ValueError("existing source revision belongs to another festival")
                cur.execute(
                    "SELECT embedding_model, embedding_version FROM rag_chunks WHERE document_id = %s LIMIT 1",
                    (existing[0],),
                )
                existing_embedding = cur.fetchone()
                if existing_embedding != (embedding_model, embedding_version):
                    raise ValueError("existing source revision needs a separate re-embedding workflow")
                return str(existing[0]), False
            for index, (content, vector) in enumerate(zip(chunks, embeddings, strict=True)):
                cur.execute("""
                    INSERT INTO rag_chunks (
                        chunk_id, document_id, chunk_index, content, embedding,
                        embedding_model, embedding_version, metadata
                    ) VALUES (%s, %s, %s, %s, %s::vector, %s, %s, %s::jsonb)
                """, (
                    str(uuid.uuid4()), document_id, index, content,
                    json.dumps(vector, separators=(",", ":")), embedding_model, embedding_version,
                    json.dumps(dict(chunk_metadata[index])) if chunk_metadata is not None else None,
                ))
    return document_id, True
