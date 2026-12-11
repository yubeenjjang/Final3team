-- 034 되돌리기: 빙고 기록을 지운다. 기록이 있으면 멈춘다(실수로 지우지 않도록).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.bingo_boards) THEN
    RAISE EXCEPTION '034_festival_bingo: 빙고 기록이 있습니다. 확인 후 직접 지우고 되돌리세요';
  END IF;
END;
$$;
DROP TABLE public.bingo_marks;
DROP TABLE public.bingo_boards;
