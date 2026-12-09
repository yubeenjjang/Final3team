-- RAG 문서의 팀 작성 근거·재확인 기한과 승인본 대체 조회 키.
-- 기존 행은 세 칸 모두 NULL로 유지한다. doc_key가 없을 때 source_url을 쓰는
-- 대체 조회 규칙은 A85 서비스 코드에서 적용한다.
ALTER TABLE public.rag_documents
  ADD COLUMN doc_key TEXT,
  ADD COLUMN basis_sources JSONB,
  ADD COLUMN recheck_at TIMESTAMPTZ;

-- basis_sources 예: [{"title":"...","publisher":"...","url":"https://...",
--                    "checked_at":"...","recheck_at":"..."}]
-- 형식·HTTPS 주소·날짜의 검사는 적재기와 A83/A85에서 수행한다.
CREATE INDEX idx_rag_documents_approved_doc_key
  ON public.rag_documents (festival_id, doc_key)
  WHERE approval_status = 'approved';
