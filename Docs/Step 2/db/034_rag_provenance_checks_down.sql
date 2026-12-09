ALTER TABLE public.rag_documents
  DROP CONSTRAINT rag_documents_basis_sources_array_check,
  DROP CONSTRAINT rag_documents_doc_key_format_check;
