BEGIN;
INSERT INTO public.data_sources (source_id, name, scope, is_realtime)
VALUES
  ('tourapi', 'TourAPI', 'national', false),
  ('seoul_culture', '서울 문화행사', 'seoul_only', false)
ON CONFLICT (source_id) DO NOTHING;

INSERT INTO public.festivals (festival_id, title, region_code, category, source_class_level2, review_status, published_at)
VALUES ('fst_T30001', '시험 5유형 축제', 'SEOUL', 'festival', 'EV01', 'approved', now());

\if :applied
SET LOCAL ROLE noldaga_service;
-- 원문 텍스트 저장 및 빈 값 차단, UNIQUE(festival_id, source_id, field)
INSERT INTO public.festival_source_texts (festival_id, source_id, field, text, raw_checksum, fetched_at)
VALUES
  ('fst_T30001', 'tourapi', 'program', '원데이 클래스 운영', 'chk1', now()),
  ('fst_T30001', 'seoul_culture', 'USE_TRGT', '누구나', 'chk2', now());

DO $$
BEGIN
  BEGIN
    INSERT INTO public.festival_source_texts (festival_id, source_id, field, text, raw_checksum, fetched_at)
    VALUES ('fst_T30001', 'tourapi', 'subevent', '   ', 'chk1', now());
    RAISE EXCEPTION 'T030a FAIL: 공백 원문이 저장됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  BEGIN
    INSERT INTO public.festival_source_texts (festival_id, source_id, field, text, raw_checksum, fetched_at)
    VALUES ('fst_T30001', 'tourapi', 'unknown_field', '내용', 'chk1', now());
    RAISE EXCEPTION 'T030a FAIL: 허용되지 않은 필드가 저장됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  BEGIN
    INSERT INTO public.festival_source_texts (festival_id, source_id, field, text, raw_checksum, fetched_at)
    VALUES ('fst_T30001', 'tourapi', 'program', '중복', 'chk1', now());
    RAISE EXCEPTION 'T030a FAIL: 같은 festival+source+field 중복이 허용됨';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  RAISE NOTICE 'T030a PASS: festival_source_texts 저장·빈값/필드/중복 제약 통과';
END $$;

-- festival_tags 새 5유형 저장, decision·pending_reason·score·coverage·answers·pet_api·UNIQUE 검증
INSERT INTO public.festival_tags (
  festival_id, tag, status, decision, pending_reason, score, coverage, answers,
  rule_id, evidence_field, evidence_quote, source_checksum, verified_by, model, prompt_version, decided_at
)
VALUES
  ('fst_T30001', 'friends_activity', 'candidate', 'recommended', NULL, 80, 83, '{"items":[]}'::jsonb,
   'v1.1', 'USE_TRGT', '누구나', 'bundle1', 'llm', 'gpt-6.2-sol', 'five-types-v1.1', now()),
  ('fst_T30001', 'friends_activity', 'candidate', 'recommended', NULL, 80, 83, '{"items":[]}'::jsonb,
   'v1.1', 'USE_TRGT', '누구나', 'bundle1', 'llm', 'gpt-6.2-sol', 'five-types-v1.2', now()),
  ('fst_T30001', 'family_relaxed', 'candidate', 'pending', 'required_unknown', 15, 25, '{"items":[]}'::jsonb,
   'v1.1', 'USE_TRGT', '누구나', 'bundle1', 'llm', 'gpt-6.2-sol', 'five-types-v1.1', now()),
  ('fst_T30001', 'pet', 'candidate', 'conditional', NULL, 65, 80, '{"items":[]}'::jsonb,
   'v1.1', 'pet_api', '야외 구역 반려견 동반 가능', 'bundle1', 'llm', 'gpt-6.2-sol', 'five-types-v1.1', now());

DO $$
BEGIN
  -- 옛 태그 차단
  BEGIN
    INSERT INTO public.festival_tags (
      festival_id, tag, status, decision, score, coverage, rule_id, source_checksum
    ) VALUES ('fst_T30001', 'photo_spot', 'candidate', 'below', 20, 40, 'v1.1', 'bundle1');
    RAISE EXCEPTION 'T030b FAIL: 옛 tag 값이 저장됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  -- pending인데 pending_reason 없음 차단
  BEGIN
    INSERT INTO public.festival_tags (
      festival_id, tag, status, decision, pending_reason, score, coverage, rule_id, source_checksum
    ) VALUES ('fst_T30001', 'solo', 'candidate', 'pending', NULL, 0, 0, 'v1.1', 'bundle2');
    RAISE EXCEPTION 'T030b FAIL: pending_reason 없는 pending이 저장됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  -- recommended인데 pending_reason 있음 차단
  BEGIN
    INSERT INTO public.festival_tags (
      festival_id, tag, status, decision, pending_reason, score, coverage, rule_id, source_checksum
    ) VALUES ('fst_T30001', 'solo', 'candidate', 'recommended', 'low_coverage', 75, 57, 'v1.1', 'bundle2');
    RAISE EXCEPTION 'T030b FAIL: non-pending에 pending_reason이 저장됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  -- 반려견 recommended인데 visit_forecast 또는 NULL 근거 차단
  BEGIN
    INSERT INTO public.festival_tags (
      festival_id, tag, status, decision, score, coverage, rule_id, evidence_field, evidence_quote, source_checksum
    ) VALUES ('fst_T30001', 'pet', 'candidate', 'recommended', 75, 80, 'v1.1', 'visit_forecast', '예측', 'bundle2');
    RAISE EXCEPTION 'T030b FAIL: 반려견 추천에 visit_forecast 근거가 허용됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  BEGIN
    INSERT INTO public.festival_tags (
      festival_id, tag, status, decision, score, coverage, rule_id, evidence_field, source_checksum
    ) VALUES ('fst_T30001', 'pet', 'candidate', 'recommended', 75, 80, 'v1.1', NULL, 'bundle3');
    RAISE EXCEPTION 'T030b FAIL: 반려견 추천에 근거 필드 NULL이 허용됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  -- 같은 (festival_id, tag, source_checksum, rule_id, prompt_version) 중복 차단
  BEGIN
    INSERT INTO public.festival_tags (
      festival_id, tag, status, decision, score, coverage, rule_id, source_checksum, verified_by, model, prompt_version
    ) VALUES ('fst_T30001', 'friends_activity', 'candidate', 'recommended', 80, 83, 'v1.1', 'bundle1', 'llm', 'gpt-6.2-sol', 'five-types-v1.1');
    RAISE EXCEPTION 'T030b FAIL: 같은 키 중복이 허용됨';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;

  RAISE NOTICE 'T030b PASS: festival_tags 5유형·decision·pending_reason·pet_api·UNIQUE 제약 통과';
END $$;

RESET ROLE;
DO $$
BEGIN
  IF has_table_privilege('noldaga_app', 'public.festival_source_texts', 'SELECT')
     OR has_table_privilege('noldaga_app', 'public.festival_source_texts', 'INSERT')
     OR to_regclass('public.idx_festival_tags_decision') IS NULL
     OR to_regclass('public.idx_festival_tags_verified') IS NOT NULL THEN
    RAISE EXCEPTION 'T030c FAIL: 권한 또는 인덱스 상태가 기대와 다름';
  END IF;
  RAISE NOTICE 'T030c PASS: 앱 계정 원문 테이블 접근 차단 및 decision 인덱스 확인';
END $$;

\else
DO $$
BEGIN
  IF to_regclass('public.festival_source_texts') IS NOT NULL
     OR to_regclass('public.idx_festival_tags_decision') IS NOT NULL
     OR to_regclass('public.idx_festival_tags_verified') IS NULL
     OR EXISTS (
       SELECT 1 FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'festival_tags'
         AND column_name IN ('decision', 'pending_reason', 'score', 'coverage', 'answers')
     ) THEN
    RAISE EXCEPTION 'T030d FAIL: 되돌리기 후 030 객체가 남았거나 005 인덱스가 없음';
  END IF;

  -- 005 옛 태그 제약 복원 확인
  INSERT INTO public.festival_tags (
    festival_id, tag, status, rule_id, evidence_field, evidence_quote, source_checksum, verified_by, model, prompt_version, decided_at
  ) VALUES (
    'fst_T30001', 'photo_spot', 'verified', 'kw_photo_v1', 'overview', '야간 포토존', 'c1', 'llm', 'm', 'p1', now()
  );
  BEGIN
    INSERT INTO public.festival_tags (festival_id, tag, rule_id, source_checksum)
    VALUES ('fst_T30001', 'friends_activity', 'v1.1', 'c1');
    RAISE EXCEPTION 'T030d FAIL: 되돌리기 후 새 tag 값이 허용됨';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  RAISE NOTICE 'T030d PASS: 되돌리기 후 005 스키마·제약·인덱스 정확히 복원';
END $$;
\endif
ROLLBACK;
