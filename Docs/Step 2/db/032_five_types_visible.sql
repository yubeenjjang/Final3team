-- 032: 맞춤 추천 5유형 판정 결과를 앱(A38)에 보여 주는 범위
-- 005의 festival_tags_public(status = 'verified')은 옛 태그 설계(규칙 후보 → 사람·LLM 검증)의 조건이라,
-- 030 이후 5유형 판정(status = 'candidate')은 앱 계정에서 하나도 보이지 않았다.
-- 12/1 팀 결정: 분류한 결과가 추천·조건부인 것만 보여 준다.
ALTER POLICY festival_tags_public ON public.festival_tags
  USING (decision IN ('recommended', 'conditional'));
