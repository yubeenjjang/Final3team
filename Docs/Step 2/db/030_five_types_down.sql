-- 030 적용을 정확히 005 상태로 되돌린다. 5유형 판정 데이터가 남아 있으면 중단한다.
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM public.festival_tags
    WHERE tag NOT IN ('family_program', 'relaxed', 'activity', 'photo_spot', 'pet_allowed', 'solo_friendly')
  ) THEN
    RAISE EXCEPTION '030_five_types: 5유형 판정 데이터가 남아 있어 되돌리기를 중단합니다';
  END IF;
END;
$$;

DROP TABLE public.festival_source_texts;

DROP INDEX public.idx_festival_tags_decision;

ALTER TABLE public.festival_tags
  DROP CONSTRAINT festival_tags_festival_id_tag_source_rule_prompt_key,
  DROP CONSTRAINT festival_tags_check2,
  DROP CONSTRAINT festival_tags_pending_reason_consistency_check,
  DROP CONSTRAINT festival_tags_evidence_field_check,
  DROP CONSTRAINT festival_tags_tag_check,
  DROP COLUMN answers,
  DROP COLUMN coverage,
  DROP COLUMN score,
  DROP COLUMN pending_reason,
  DROP COLUMN decision,
  ADD CONSTRAINT festival_tags_tag_check
    CHECK (tag IN ('family_program', 'relaxed', 'activity', 'photo_spot', 'pet_allowed', 'solo_friendly')),
  ADD CONSTRAINT festival_tags_evidence_field_check
    CHECK (evidence_field IN (
      'overview', 'program', 'subevent', 'agelimit', 'playtime',
      'festivaltype', 'cat3', 'visit_forecast'
    )),
  ADD CONSTRAINT festival_tags_festival_id_tag_source_checksum_key
    UNIQUE (festival_id, tag, source_checksum),
  ADD CONSTRAINT festival_tags_check2
    CHECK (
      tag <> 'pet_allowed'
      OR status <> 'verified'
      OR evidence_field IN ('overview', 'program', 'subevent', 'agelimit')
    );

CREATE INDEX idx_festival_tags_verified
  ON public.festival_tags (tag, festival_id)
  WHERE status = 'verified';
