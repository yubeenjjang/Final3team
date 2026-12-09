-- RAG 문서의 팀 작성 근거·재확인 기한과 승인본 대체 조회 키.
-- 기존 행은 세 칸 모두 NULL로 유지한다. doc_key가 없을 때 source_url을 쓰는
-- 대체 조회 규칙은 A85 서비스 코드에서 적용한다.
ALTER TABLE public.rag_documents
  ADD COLUMN doc_key TEXT,
  ADD COLUMN basis_sources JSONB,
  ADD COLUMN recheck_at TIMESTAMPTZ,
  ADD CONSTRAINT rag_documents_doc_key_format_check
    CHECK (doc_key IS NULL OR doc_key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
  ADD CONSTRAINT rag_documents_basis_sources_array_check
    CHECK (basis_sources IS NULL OR jsonb_typeof(basis_sources) = 'array');

-- basis_sources 예: [{"title":"...","publisher":"...","url":"https://...",
--                    "checked_at":"...","recheck_at":"..."}]
-- 문서 recheck_at은 basis_sources의 recheck_at 중 가장 이른 시각을
-- 적재기가 계산한다. 각 근거의 HTTPS 주소·날짜는 적재기에서 검사한다.
CREATE INDEX idx_rag_documents_approved_doc_key
  ON public.rag_documents (festival_id, doc_key)
  WHERE approval_status = 'approved';
