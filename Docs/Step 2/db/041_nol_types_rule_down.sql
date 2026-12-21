DELETE FROM public.festival_tags WHERE prompt_version = 'nol-types-v1';

ALTER POLICY festival_tags_public ON public.festival_tags
  USING (
    decision IN ('recommended', 'conditional')
    AND public.festival_tag_visible_v17(festival_id, tag, tag_id, prompt_version)
  );

DROP FUNCTION IF EXISTS public.festival_tag_visible_v2(text, text, bigint, text);

DROP INDEX IF EXISTS public.idx_festival_tags_nol_latest;
DROP INDEX IF EXISTS public.idx_festival_tags_legacy_unique;

-- 030에서 추가한 원래 제약을 되돌린다.
ALTER TABLE public.festival_tags
  DROP CONSTRAINT IF EXISTS festival_tags_festival_id_tag_source_rule_prompt_key,
  DROP CONSTRAINT IF EXISTS festival_tags_evidence_field_check,
  DROP CONSTRAINT IF EXISTS festival_tags_check2,
  ADD CONSTRAINT festival_tags_festival_id_tag_source_rule_prompt_key
    UNIQUE (festival_id, tag, source_checksum, rule_id, prompt_version),
  ADD CONSTRAINT festival_tags_evidence_field_check
    CHECK (evidence_field IN (
      'overview', 'program', 'subevent', 'agelimit', 'playtime',
      'festivaltype', 'cat3', 'visit_forecast',
      'USE_TRGT', 'THEMECODE', 'usetimefestival', 'bookingplace', 'pet_api'
    )),
  ADD CONSTRAINT festival_tags_check2
    CHECK (
      tag <> 'pet'
      OR (status <> 'verified' AND decision NOT IN ('recommended', 'conditional'))
      OR (evidence_field IS NOT NULL AND evidence_field IN ('overview', 'program', 'subevent', 'agelimit', 'pet_api'))
    );
