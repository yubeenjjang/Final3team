-- 031이 게시한 뒤 게시 상태와 분류가 바뀌지 않은 행만 복원한다.
LOCK TABLE public.festivals IN ACCESS EXCLUSIVE MODE;

UPDATE public.festivals f
SET review_status = h.before_value->>'review_status',
    published_at = (h.before_value->>'published_at')::timestamptz
FROM public.festival_change_history h
WHERE f.festival_id = h.festival_id
  AND h.field = 'publication_migration' AND h.after_value @> '{"migration":"031"}'::jsonb
  AND f.review_status = h.after_value->>'review_status'
  AND f.published_at = (h.after_value->>'published_at')::timestamptz
  AND f.source_class_level2 = h.after_value->>'source_class_level2'
  AND NOT EXISTS (
    SELECT 1 FROM public.festival_change_history later
    WHERE later.festival_id = h.festival_id AND later.change_id > h.change_id
      AND (
        later.field IN ('review_status', 'published_at', 'category', 'source_class_level2', 'source_classification')
        OR (later.field = 'review_decision' AND later.after_value->>'decision' = 'approve')
      )
  );

DELETE FROM public.festival_change_history
WHERE field = 'publication_migration' AND after_value @> '{"migration":"031"}'::jsonb;

ALTER POLICY festivals_public ON public.festivals
  USING (
    category = 'festival' AND source_class_level2 = 'EV01'
    AND review_status = 'approved' AND published_at IS NOT NULL
  );
