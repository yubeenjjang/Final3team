-- 030 다음에 파일 단위 트랜잭션으로 적용한다. 원본 참조의 RLS는 festivals 공개 범위를 따른다.
ALTER POLICY festivals_public ON public.festivals
  USING (
    source_class_level2 IN ('EV01', 'EV02', 'EV03')
    AND review_status = 'approved' AND published_at IS NOT NULL
  );

WITH published AS (
  UPDATE public.festivals f
  SET review_status = 'approved', published_at = now()
  WHERE f.source_class_level2 IN ('EV02', 'EV03')
    AND f.review_status = 'pending' AND f.published_at IS NULL
    -- 검토 거절은 축제 행을 수정하지 않고 대기열에 기록한다.
    AND NOT EXISTS (
      SELECT 1 FROM public.festival_review_queue q
      WHERE q.festival_id = f.festival_id AND q.approval_status = 'rejected'
    )
  RETURNING festival_id, source_class_level2, review_status, published_at
)
INSERT INTO public.festival_change_history
  (festival_id, field, before_value, after_value, actor, changed_at)
SELECT festival_id, 'publication_migration',
       '{"review_status":"pending","published_at":null}'::jsonb,
       jsonb_build_object(
         'migration', '031', 'review_status', review_status,
         'published_at', published_at, 'source_class_level2', source_class_level2
       ),
       'ingestion', published_at
FROM published;
