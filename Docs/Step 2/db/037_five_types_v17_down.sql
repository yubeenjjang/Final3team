DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.festival_tags WHERE score IS NULL OR coverage IS NULL) THEN
    RAISE EXCEPTION '037_five_types_v17: score 또는 coverage가 NULL인 판정이 남아 있습니다';
  END IF;
END;
$$;

ALTER POLICY festival_tags_public ON public.festival_tags
  USING (decision IN ('recommended', 'conditional'));
DROP FUNCTION public.festival_tag_visible_v17(text, text, bigint, text);

ALTER TABLE public.festival_tags
  ALTER COLUMN score SET NOT NULL,
  ALTER COLUMN coverage SET NOT NULL,
  DROP CONSTRAINT festival_tags_pending_reason_check,
  ADD CONSTRAINT festival_tags_pending_reason_check
    CHECK (pending_reason IN ('required_unknown', 'low_coverage'));
