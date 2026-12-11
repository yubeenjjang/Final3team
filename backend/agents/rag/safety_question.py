"""Source-checked answer boundary for approved common safety guidance.

This is a read-only Agent component. Live A06 routing and screen rendering are
separate integration work; immediate threats must pass the safety gate first.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable
from urllib.parse import urlparse

from agents.rag.embedding import MODEL, embed_texts
from agents.rag.search import search_common_safety_evidence


def _https_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username and not parsed.password


def _source_for(candidate: dict) -> dict:
    if candidate.get("festival_id") is not None or not candidate.get("document_id") or not candidate.get("chunk_id"):
        raise ValueError("safety evidence must be a common document with IDs")
    if not isinstance(candidate.get("content"), str) or not candidate["content"].strip():
        raise ValueError("safety evidence needs content")
    if not _https_url(candidate.get("source_url")):
        raise ValueError("safety evidence needs an HTTPS source")
    author = candidate.get("authored_by")
    if author == "source":
        publisher = candidate.get("publisher")
        if not isinstance(publisher, str) or not publisher.strip():
            raise ValueError("official safety evidence needs a publisher")
        return {"document_id": candidate["document_id"], "label": f"공식 안내({publisher})",
                "source_url": candidate["source_url"], "basis_sources": []}
    if author == "team":
        bases = candidate.get("basis_sources")
        if not isinstance(bases, list) or not bases:
            raise ValueError("team safety evidence needs official bases")
        for base in bases:
            if (not isinstance(base, dict) or not _https_url(base.get("url"))
                    or not isinstance(base.get("publisher"), str) or not base["publisher"].strip()):
                raise ValueError("team safety evidence has an invalid official base")
        return {"document_id": candidate["document_id"], "label": "놀다가 운영 수칙",
                "source_url": candidate["source_url"], "basis_sources": bases}
    raise ValueError("unreviewed safety author is not accepted")


def retrieve_common_safety_question(
    connection, *, question: str, as_of: datetime, embedding_version: str,
    api_key: str, limit: int = 5,
) -> dict:
    """Embed and retrieve common safety evidence; reject malformed provenance."""
    if not isinstance(question, str) or not question.strip() or len(question) > 500:
        raise ValueError("question must contain 1-500 characters")
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    if not isinstance(embedding_version, str) or not embedding_version.strip():
        raise ValueError("embedding_version is required")
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    vectors, usage = embed_texts([question], api_key)
    candidates = search_common_safety_evidence(
        connection, query_vector=vectors[0], as_of=as_of,
        embedding_model=MODEL, embedding_version=embedding_version, limit=limit,
    )
    for candidate in candidates:
        _source_for(candidate)
    return {"status": "candidates" if candidates else "no_evidence",
            "candidates": candidates, "embedding_model": MODEL,
            "embedding_version": embedding_version, "embedding_usage": usage}


def answer_from_safety_retrieval(
    retrieval: dict, *, question: str,
    generate: Callable[[str, list[dict]], dict],
) -> dict:
    """Accept only citations from retrieved common safety documents."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question is required")
    candidates = retrieval.get("candidates")
    if retrieval.get("status") == "no_evidence" and candidates == []:
        return {"decision": "abstain", "answer": "승인된 안전 안내 근거를 확인할 수 없습니다.",
                "citation_ids": [], "sources": []}
    if retrieval.get("status") != "candidates" or not isinstance(candidates, list) or not candidates:
        raise ValueError("invalid retrieval status or candidates")
    sources = {}
    for candidate in candidates:
        source = _source_for(candidate)
        doc_id = source["document_id"]
        if doc_id in sources and sources[doc_id] != source:
            raise ValueError("document has conflicting provenance")
        sources[doc_id] = source
    decision = generate(question, candidates)
    if not isinstance(decision, dict) or decision.get("decision") not in {"answer", "abstain"}:
        raise ValueError("invalid safety answer decision")
    answer, citations = decision.get("answer"), decision.get("citation_ids")
    if not isinstance(answer, str) or not answer.strip() or not isinstance(citations, list):
        raise ValueError("answer or citations missing")
    if decision["decision"] == "abstain":
        if citations:
            raise ValueError("abstention must not cite documents")
        return {"decision": "abstain", "answer": answer, "citation_ids": [], "sources": []}
    if not citations or any(not isinstance(ref, str) or ref not in sources for ref in citations):
        raise ValueError("answer cites missing or unapproved safety evidence")
    unique_ids = list(dict.fromkeys(citations))
    return {"decision": "answer", "answer": answer, "citation_ids": unique_ids,
            "sources": [sources[ref] for ref in unique_ids]}
