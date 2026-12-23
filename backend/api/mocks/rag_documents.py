"""AUTH_PROVIDER=mock에서 쓰는 RAG 공식 문서 검토 메모리 저장소(시험·화면 연동용)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock
from uuid import UUID

from api.schemas.rag_documents import (
    RagBasisSource, RagChunkPreview, RagDocumentDetail, RagDocumentEvent, RagDocumentItem, RagDocumentPage,
    RagDocumentQuery, RagDocumentReview, RagDocumentReviewResult,
)
from api.services.rag_content import RagContentUnsafe, check_chunk
from api.services.notices import now_kst
from api.services.rag_documents import (
    MAX_PREVIEW_CHUNKS, PREVIEW_CHARS, already_reviewed, checksum_mismatch, document_not_found, no_chunks,
    supersede_cutoff,
)


@dataclass
class MemoryDocument:
    item: RagDocumentItem
    chunk_texts: tuple[str, ...] = ()
    events: list[RagDocumentEvent] = field(default_factory=list)
    basis_sources: list[RagBasisSource] | None = None
    chunk_source_urls: dict[int, list[str]] = field(default_factory=dict)


class MemoryRagDocumentStore:
    def __init__(self, clock: Callable[[], datetime] = now_kst) -> None:
        self._clock = clock
        self._lock = Lock()
        self._documents: dict[UUID, MemoryDocument] = {}

    def add(
        self, item: RagDocumentItem, chunk_texts: list[str] | None = None, *,
        basis_sources: list[RagBasisSource] | None = None,
        chunk_source_urls: dict[int, list[str]] | None = None,
    ) -> None:
        chunks = tuple(chunk_texts or ())
        with self._lock:
            self._documents[item.document_id] = MemoryDocument(
                replace_item(item, chunk_count=len(chunks)), chunks, basis_sources=basis_sources,
                chunk_source_urls={index: list(urls) for index, urls in (chunk_source_urls or {}).items()},
            )

    def list(self, query: RagDocumentQuery) -> RagDocumentPage:
        with self._lock:
            now = self._clock()
            rows = [
                doc.item for doc in self._documents.values()
                if (query.approval_status is None or doc.item.approval_status == query.approval_status)
                and (query.festival_id is None or doc.item.festival_id == query.festival_id)
            ]
        rows.sort(key=lambda item: (item.created_at, str(item.document_id)), reverse=True)
        start = (query.page - 1) * query.page_size
        return RagDocumentPage(
            items=[_with_recheck_status(item, now) for item in rows[start:start + query.page_size]],
            page=query.page, page_size=query.page_size, total=len(rows),
        )

    def get(self, document_id: UUID) -> RagDocumentDetail:
        with self._lock:
            doc = self._documents.get(document_id)
            if doc is None:
                raise document_not_found()
            return RagDocumentDetail(
                **_with_recheck_status(doc.item, self._clock()).model_dump(),
                chunks=[
                    RagChunkPreview(chunk_index=index, preview=content[:PREVIEW_CHARS],
                                    embedding_model="mock", embedding_version="mock")
                    for index, content in enumerate(doc.chunk_texts[:MAX_PREVIEW_CHUNKS])
                ],
                events=list(doc.events), basis_sources=doc.basis_sources,
            )

    def review(self, document_id: UUID, payload: RagDocumentReview, actor: UUID) -> RagDocumentReviewResult:
        with self._lock:
            doc = self._documents.get(document_id)
            if doc is None:
                raise document_not_found()
            item = doc.item
            if item.approval_status != "pending":
                raise already_reviewed()
            if item.checksum != payload.checksum:
                raise checksum_mismatch()
            now = self._clock()
            superseded: list[UUID] = []
            if payload.decision == "reject":
                doc.item = replace_item(item, approval_status="rejected")
                doc.events.append(RagDocumentEvent(action="reject", actor=actor, reason=payload.reason, created_at=now))
            else:
                if item.chunk_count == 0:
                    raise no_chunks()
                issues = []
                for index, content in enumerate(doc.chunk_texts):
                    issue = check_chunk(
                        index, content, source_url=item.source_url, basis_sources=doc.basis_sources,
                        chunk_source_urls=doc.chunk_source_urls.get(index),
                    )
                    if issue is not None:
                        issues.append(issue)
                if issues:
                    raise RagContentUnsafe(issues)
                cutoff = supersede_cutoff(item.effective_from, now)
                for other in self._documents.values():
                    old = other.item
                    same_key = item.doc_key is not None and old.doc_key == item.doc_key
                    same_url_with_missing_key = (
                        (item.doc_key is None or old.doc_key is None) and old.source_url == item.source_url
                    )
                    if (old.document_id != item.document_id and old.approval_status == "approved"
                            and old.festival_id == item.festival_id and (same_key or same_url_with_missing_key)
                            and (old.effective_to is None or old.effective_to > cutoff)):
                        other.item = replace_item(old, effective_to=cutoff)
                        other.events.append(RagDocumentEvent(
                            action="supersede", actor=actor, reason=f"개정본 {item.document_id} 승인", created_at=now,
                        ))
                        superseded.append(old.document_id)
                doc.item = replace_item(item, approval_status="approved", approved_by=actor, approved_at=now)
                doc.events.append(RagDocumentEvent(action="approve", actor=actor, reason=payload.reason, created_at=now))
            result = doc.item
        return RagDocumentReviewResult(
            document_id=result.document_id, approval_status=result.approval_status, approved_by=result.approved_by,
            approved_at=result.approved_at, effective_from=result.effective_from, effective_to=result.effective_to,
            superseded_document_ids=sorted(superseded, key=str),
        )


def replace_item(item: RagDocumentItem, **changes: object) -> RagDocumentItem:
    return item.model_copy(update=changes)


def _with_recheck_status(item: RagDocumentItem, now: datetime) -> RagDocumentItem:
    return replace_item(item, recheck_overdue=item.recheck_at is not None and item.recheck_at <= now)


memory_store = MemoryRagDocumentStore()
