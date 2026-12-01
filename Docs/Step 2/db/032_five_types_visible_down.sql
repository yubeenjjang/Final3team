-- 032 되돌리기: 005의 공개 조건(검증 완료 태그만)으로 복원한다.
ALTER POLICY festival_tags_public ON public.festival_tags
  USING (status = 'verified');
