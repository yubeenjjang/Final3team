-- 033이 적용된 DB의 마이그레이션 해시를 유지하며 출처 메타데이터 형식을 제한한다.
ALTER TABLE public.rag_documents
  ADD CONSTRAINT rag_documents_doc_key_format_check
    CHECK (doc_key IS NULL OR doc_key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
  ADD CONSTRAINT rag_documents_basis_sources_array_check
    CHECK (basis_sources IS NULL OR jsonb_typeof(basis_sources) = 'array');
