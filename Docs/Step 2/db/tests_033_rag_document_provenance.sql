-- 033_rag_document_provenance 시험: applied=true(적용 뒤) / applied=false(되돌린 뒤)
-- 값이 있을 때 되돌리기가 멈추는지는 run_tests.sh 단계(T033p)에서 확인한다(되돌리기 SQL을 직접 실행해야 함).
BEGIN;
INSERT INTO public.rag_documents (document_id, title, category, source_url, collected_at, checksum)
VALUES ('00000000-0000-0000-0000-00000000d033', '시험 안내 033', 'faq', 'https://example.test/t033', now(), 'c033');

\if :applied
DO $$
DECLARE
  n int;
BEGIN
  SELECT count(*) INTO n FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = 'rag_documents' AND is_nullable = 'YES'
    AND ((column_name = 'doc_key' AND data_type = 'text')
      OR (column_name = 'basis_sources' AND data_type = 'jsonb')
      OR (column_name = 'recheck_at' AND data_type = 'timestamp with time zone'));
  IF n <> 3 THEN
    RAISE EXCEPTION 'T033a FAIL: doc_key·basis_sources·recheck_at 칸 형식이 다르거나 빈 값을 허용하지 않음 (%개 일치)', n;
  END IF;
  IF EXISTS (SELECT 1 FROM public.rag_documents
             WHERE document_id = '00000000-0000-0000-0000-00000000d033'
               AND (doc_key IS NOT NULL OR basis_sources IS NOT NULL OR recheck_at IS NOT NULL)) THEN
    RAISE EXCEPTION 'T033a FAIL: 새 칸을 넣지 않은 문서에 값이 채워짐';
  END IF;
  RAISE NOTICE 'T033a PASS: 세 칸 추가(빈 값 허용), 새 칸 없이 넣은 문서는 모두 NULL';
END $$;

DO $$
DECLARE
  bad text;
BEGIN
  UPDATE public.rag_documents SET doc_key = 'heat-guide-2026'
  WHERE document_id = '00000000-0000-0000-0000-00000000d033';
  FOREACH bad IN ARRAY ARRAY['Heat-Guide', 'heat guide', 'heat_guide', '-heat', 'heat-', 'heat--guide', '', '열사병']
  LOOP
    BEGIN
      UPDATE public.rag_documents SET doc_key = bad
      WHERE document_id = '00000000-0000-0000-0000-00000000d033';
      RAISE EXCEPTION 'T033b FAIL: 형식이 틀린 doc_key "%"가 저장됨', bad;
    EXCEPTION WHEN check_violation THEN NULL;
    END;
  END LOOP;
  RAISE NOTICE 'T033b PASS: doc_key는 소문자·숫자·하이픈만 허용(대문자·공백·밑줄·앞뒤/연속 하이픈·빈 문자열·한글 거부)';
END $$;

DO $$
DECLARE
  bad jsonb;
BEGIN
  UPDATE public.rag_documents
  SET basis_sources = '[{"title":"시험 근거","publisher":"시험 기관","url":"https://example.test/basis",
                         "checked_at":"2026-12-09T00:00:00+09:00","recheck_at":"2027-03-09T00:00:00+09:00"}]',
      recheck_at = '2027-03-09T00:00:00+09:00'
  WHERE document_id = '00000000-0000-0000-0000-00000000d033';
  UPDATE public.rag_documents SET basis_sources = '[]'
  WHERE document_id = '00000000-0000-0000-0000-00000000d033';
  FOREACH bad IN ARRAY ARRAY['"https://example.test/basis"'::jsonb, '{"url":"https://example.test"}'::jsonb, '1'::jsonb, 'null'::jsonb]
  LOOP
    BEGIN
      UPDATE public.rag_documents SET basis_sources = bad
      WHERE document_id = '00000000-0000-0000-0000-00000000d033';
      RAISE EXCEPTION 'T033c FAIL: 목록이 아닌 basis_sources %가 저장됨', bad;
    EXCEPTION WHEN check_violation THEN NULL;
    END;
  END LOOP;
  RAISE NOTICE 'T033c PASS: basis_sources는 목록(빈 목록 포함)만 허용, 문자열·객체·숫자·JSON null 거부';
END $$;

DO $$
DECLARE
  def text;
BEGIN
  SELECT indexdef INTO def FROM pg_indexes
  WHERE schemaname = 'public' AND indexname = 'idx_rag_documents_approved_doc_key';
  IF def IS NULL
     OR def NOT LIKE '%ON public.rag_documents%(festival_id, doc_key)%'
     OR def NOT LIKE '%WHERE (approval_status = ''approved''::text)%'
     OR def LIKE 'CREATE UNIQUE%' THEN
    RAISE EXCEPTION 'T033d FAIL: 승인본 doc_key 조회 색인이 없거나 조건이 다름: %', def;
  END IF;
  RAISE NOTICE 'T033d PASS: 승인본 (festival_id, doc_key) 부분 색인 있음(중복 허용: 옛 판은 effective_to로만 마감)';
END $$;

DO $$
BEGIN
  IF NOT has_column_privilege('noldaga_service', 'public.rag_documents', 'doc_key', 'INSERT')
     OR NOT has_column_privilege('noldaga_service', 'public.rag_documents', 'basis_sources', 'UPDATE')
     OR NOT has_column_privilege('noldaga_service', 'public.rag_documents', 'recheck_at', 'SELECT') THEN
    RAISE EXCEPTION 'T033e FAIL: 서비스 계정이 새 칸을 읽거나 쓸 수 없음';
  END IF;
  IF has_column_privilege('noldaga_app', 'public.rag_documents', 'doc_key', 'UPDATE')
     OR has_column_privilege('noldaga_app', 'public.rag_documents', 'basis_sources', 'UPDATE')
     OR has_column_privilege('noldaga_app', 'public.rag_documents', 'recheck_at', 'UPDATE') THEN
    RAISE EXCEPTION 'T033e FAIL: 앱 계정이 새 칸을 고칠 수 있음';
  END IF;
  RAISE NOTICE 'T033e PASS: 서비스 계정은 새 칸 읽기·쓰기 가능, 앱 계정은 새 칸 수정 권한 없음';
END $$;
\else
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = 'rag_documents'
               AND column_name IN ('doc_key', 'basis_sources', 'recheck_at'))
     OR EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'public.rag_documents'::regclass
                  AND conname IN ('rag_documents_doc_key_format_check', 'rag_documents_basis_sources_array_check'))
     OR to_regclass('public.idx_rag_documents_approved_doc_key') IS NOT NULL THEN
    RAISE EXCEPTION 'T033f FAIL: 되돌리기 후 033 칸·검사·색인이 남음';
  END IF;
  IF to_regclass('public.idx_rag_documents_approved_source') IS NULL THEN
    RAISE EXCEPTION 'T033f FAIL: 되돌리기가 029의 주소 기준 색인까지 지움';
  END IF;
  RAISE NOTICE 'T033f PASS: 되돌리기 후 033 칸·검사·색인 없음, 029 주소 기준 색인은 유지';
END $$;
\endif
ROLLBACK;
