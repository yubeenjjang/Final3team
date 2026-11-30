-- 029 다음에 파일 단위 트랜잭션으로 적용한다.
-- 맞춤 추천 5유형 점수표 v1.1 저장 형식(festival_source_texts 신설 + festival_tags 확장).

-- 옛 6개 tag 값 줄이 남아 있으면 적용을 중단한다.
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM public.festival_tags
    WHERE tag NOT IN ('family_relaxed', 'friends_activity', 'couple_photo', 'pet', 'solo')
  ) THEN
    RAISE EXCEPTION '030_five_types: 옛 tag 값이 남아 있어 적용을 중단합니다';
  END IF;
END;
$$;

-- 축제 원문 필드 저장(TourAPI detailCommon2/detailIntro2 + 서울 문화행사 연결 항목)
-- 빈 값은 저장하지 않는다(= "정보 없음").
CREATE TABLE public.festival_source_texts (
  text_id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  festival_id  TEXT NOT NULL REFERENCES public.festivals(festival_id) ON DELETE CASCADE,
  source_id    TEXT NOT NULL REFERENCES public.data_sources(source_id),
  field        TEXT NOT NULL CHECK (field IN (
    'overview', 'program', 'subevent', 'playtime', 'agelimit',
    'usetimefestival', 'bookingplace', 'eventplace',
    'USE_TRGT', 'THEMECODE', 'IS_FREE', 'PRO_TIME'
  )),
  text         TEXT NOT NULL CHECK (btrim(text) <> ''),
  raw_checksum TEXT NOT NULL,
  fetched_at   TIMESTAMPTZ NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (festival_id, source_id, field)
);

ALTER TABLE public.festival_source_texts ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.festival_source_texts TO noldaga_service;

-- festival_tags 확장(점수표 v1.1 8절)
DROP INDEX public.idx_festival_tags_verified;

ALTER TABLE public.festival_tags
  DROP CONSTRAINT festival_tags_tag_check,
  DROP CONSTRAINT festival_tags_evidence_field_check,
  DROP CONSTRAINT festival_tags_check2,
  DROP CONSTRAINT festival_tags_festival_id_tag_source_checksum_key,
  ADD COLUMN decision TEXT NOT NULL
    CONSTRAINT festival_tags_decision_check
    CHECK (decision IN ('recommended', 'conditional', 'pending', 'excluded', 'below')),
  ADD COLUMN pending_reason TEXT
    CONSTRAINT festival_tags_pending_reason_check
    CHECK (pending_reason IN ('required_unknown', 'low_coverage')),
  ADD COLUMN score INT NOT NULL
    CONSTRAINT festival_tags_score_check
    CHECK (score BETWEEN 0 AND 100),
  ADD COLUMN coverage INT NOT NULL
    CONSTRAINT festival_tags_coverage_check
    CHECK (coverage BETWEEN 0 AND 100),
  ADD COLUMN answers JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD CONSTRAINT festival_tags_tag_check
    CHECK (tag IN ('family_relaxed', 'friends_activity', 'couple_photo', 'pet', 'solo')),
  ADD CONSTRAINT festival_tags_evidence_field_check
    CHECK (evidence_field IN (
      'overview', 'program', 'subevent', 'agelimit', 'playtime',
      'festivaltype', 'cat3', 'visit_forecast',
      'USE_TRGT', 'THEMECODE', 'usetimefestival', 'bookingplace', 'pet_api'
    )),
  ADD CONSTRAINT festival_tags_pending_reason_consistency_check
    CHECK (
      (decision = 'pending' AND pending_reason IS NOT NULL)
      OR (decision <> 'pending' AND pending_reason IS NULL)
    ),
  ADD CONSTRAINT festival_tags_check2
    CHECK (
      tag <> 'pet'
      OR (status <> 'verified' AND decision NOT IN ('recommended', 'conditional'))
      OR (evidence_field IS NOT NULL AND evidence_field IN ('overview', 'program', 'subevent', 'agelimit', 'pet_api'))
    ),
  ADD CONSTRAINT festival_tags_festival_id_tag_source_rule_prompt_key
    UNIQUE (festival_id, tag, source_checksum, rule_id, prompt_version);

CREATE INDEX idx_festival_tags_decision
  ON public.festival_tags (tag, festival_id, decided_at DESC)
  WHERE decision IN ('recommended', 'conditional');
