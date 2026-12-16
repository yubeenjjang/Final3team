-- v1.7은 점수 대신 유형별 판단과 인용을 저장한다.
ALTER TABLE public.festival_tags
  ALTER COLUMN score DROP NOT NULL,
  ALTER COLUMN coverage DROP NOT NULL,
  DROP CONSTRAINT festival_tags_pending_reason_check,
  ADD CONSTRAINT festival_tags_pending_reason_check
    CHECK (pending_reason IN ('required_unknown', 'low_coverage', 'insufficient_core_evidence'));

-- 앱 계정에 보이지 않는 보류·제외도 이전 버전이나 이전 판정을 대체한다.
-- RLS 안에서 같은 테이블을 읽으므로, 소유자 권한으로 판정 ID만 비교한다.
CREATE FUNCTION public.festival_tag_visible_v17(festival text, scenario text, row_id bigint, version text)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  SELECT CASE WHEN version = 'five-types-v1.7' THEN row_id = (
    SELECT ft.tag_id FROM public.festival_tags ft
    WHERE ft.festival_id = festival AND ft.tag = scenario AND ft.prompt_version = 'five-types-v1.7'
    ORDER BY ft.decided_at DESC NULLS LAST, ft.tag_id DESC LIMIT 1
  ) ELSE NOT EXISTS (
    SELECT 1 FROM public.festival_tags ft
    WHERE ft.festival_id = festival AND ft.prompt_version = 'five-types-v1.7'
  ) END
$$;

REVOKE ALL ON FUNCTION public.festival_tag_visible_v17(text, text, bigint, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.festival_tag_visible_v17(text, text, bigint, text) TO noldaga_app;

ALTER POLICY festival_tags_public ON public.festival_tags
  USING (
    decision IN ('recommended', 'conditional')
    AND public.festival_tag_visible_v17(festival_id, tag, tag_id, prompt_version)
  );
