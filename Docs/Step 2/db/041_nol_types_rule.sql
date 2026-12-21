-- 원문이 돌아오거나 같은 원문의 점수가 달라져도 새 판정으로 남긴다.
ALTER TABLE public.festival_tags
  DROP CONSTRAINT IF EXISTS festival_tags_festival_id_tag_source_rule_prompt_key;

CREATE UNIQUE INDEX IF NOT EXISTS idx_festival_tags_legacy_unique
  ON public.festival_tags (festival_id, tag, source_checksum, rule_id, prompt_version)
  WHERE prompt_version IS DISTINCT FROM 'nol-types-v1';

CREATE INDEX IF NOT EXISTS idx_festival_tags_nol_latest
  ON public.festival_tags (festival_id, tag, decided_at DESC NULLS LAST, tag_id DESC)
  WHERE prompt_version = 'nol-types-v1';

-- 030의 원문 칸에 규칙 버전 전용 인용을 추가한다.
ALTER TABLE public.festival_tags
  DROP CONSTRAINT IF EXISTS festival_tags_evidence_field_check,
  DROP CONSTRAINT IF EXISTS festival_tags_check2,
  ADD CONSTRAINT festival_tags_evidence_field_check
    CHECK (
      evidence_field IN (
        'overview', 'program', 'subevent', 'agelimit', 'playtime',
        'festivaltype', 'cat3', 'visit_forecast', 'USE_TRGT', 'THEMECODE',
        'usetimefestival', 'bookingplace', 'pet_api'
      )
      OR (
        prompt_version IS NOT DISTINCT FROM 'nol-types-v1'
        AND evidence_field IN ('title', 'eventplace', 'IS_FREE', 'PRO_TIME')
      )
    ),
  ADD CONSTRAINT festival_tags_check2
    CHECK (
      tag <> 'pet'
      OR (status <> 'verified' AND decision NOT IN ('recommended', 'conditional'))
      OR (evidence_field IS NOT NULL AND evidence_field IN (
        'overview', 'program', 'subevent', 'agelimit', 'pet_api'
      ))
      OR (
        prompt_version IS NOT DISTINCT FROM 'nol-types-v1'
        AND evidence_field IS NOT NULL AND evidence_field IN ('eventplace', 'title')
      )
      -- 규칙 후보는 수집한 다른 원문 칸도 인용할 수 있다.
      OR (
        prompt_version IS NOT DISTINCT FROM 'nol-types-v1'
        AND verified_by IS NOT DISTINCT FROM 'rule' AND status = 'candidate' AND decision = 'recommended'
        AND evidence_field IS NOT NULL AND evidence_quote IS NOT NULL
      )
    );

-- 037과 같이 테이블 소유자의 마이그레이션 세션에서 생성한다.
CREATE OR REPLACE FUNCTION public.festival_tag_visible_v2(festival text, scenario text, row_id bigint, version text)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  SELECT CASE
    WHEN version = 'nol-types-v1' THEN row_id = (
      SELECT ft.tag_id FROM public.festival_tags ft
      WHERE ft.festival_id = festival AND ft.tag = scenario AND ft.prompt_version = 'nol-types-v1'
      ORDER BY ft.decided_at DESC NULLS LAST, ft.tag_id DESC LIMIT 1
    )
    WHEN version = 'five-types-v1.7' THEN NOT EXISTS (
      SELECT 1 FROM public.festival_tags ft
      WHERE ft.festival_id = festival AND ft.tag = scenario AND ft.prompt_version = 'nol-types-v1'
    ) AND row_id = (
      SELECT ft.tag_id FROM public.festival_tags ft
      WHERE ft.festival_id = festival AND ft.tag = scenario AND ft.prompt_version = 'five-types-v1.7'
      ORDER BY ft.decided_at DESC NULLS LAST, ft.tag_id DESC LIMIT 1
    )
    ELSE NOT EXISTS (
      SELECT 1 FROM public.festival_tags ft
      WHERE ft.festival_id = festival AND ft.prompt_version IN ('five-types-v1.7', 'nol-types-v1')
    )
  END
$$;

REVOKE ALL ON FUNCTION public.festival_tag_visible_v2(text, text, bigint, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.festival_tag_visible_v2(text, text, bigint, text) TO noldaga_app;

ALTER POLICY festival_tags_public ON public.festival_tags
  USING (
    decision IN ('recommended', 'conditional')
    -- 앱 계정의 festivals RLS를 그대로 따른다.
    AND EXISTS (SELECT 1 FROM public.festivals f WHERE f.festival_id = festival_tags.festival_id)
    AND public.festival_tag_visible_v2(festival_id, tag, tag_id, prompt_version)
  );
