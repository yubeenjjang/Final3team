-- 입력된 출처·재확인 정보를 지우지 않도록 값이 있으면 되돌리기를 중단한다.
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM public.rag_documents
    WHERE doc_key IS NOT NULL OR basis_sources IS NOT NULL OR recheck_at IS NOT NULL
  ) THEN
    RAISE EXCEPTION '033_rag_document_provenance: 보존해야 하는 RAG 문서 정보가 있습니다';
  END IF;
END;
$$;

DROP INDEX public.idx_rag_documents_approved_doc_key;
ALTER TABLE public.rag_documents
  DROP CONSTRAINT rag_documents_basis_sources_array_check,
  DROP CONSTRAINT rag_documents_doc_key_format_check,
  DROP COLUMN recheck_at,
  DROP COLUMN basis_sources,
  DROP COLUMN doc_key;
