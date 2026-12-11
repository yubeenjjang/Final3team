-- 축제 빙고 + 오늘의 축제 카드 (제안 FR-W02·W03, API A86~A89)
-- 구현안: Docs/3team/축제현장_기능_구현안_빙고카드_응원봉프레임.md 2.3
-- 위치 좌표는 저장하지 않는다. 카드는 bingo_marks에서 계산하므로 테이블이 없다.

CREATE TABLE public.bingo_boards (
  board_id     TEXT PRIMARY KEY CHECK (board_id ~ '^bgb_[0-9A-Za-z]{6,26}$'),
  festival_id  TEXT NOT NULL REFERENCES public.festivals(festival_id),
  owner_id     UUID NOT NULL REFERENCES public.users(user_id),
  room_id      TEXT REFERENCES public.chat_rooms(room_id),               -- NULL이면 혼자 하는 판
  source       TEXT NOT NULL DEFAULT 'template' CHECK (source IN ('template','ai')),
  cells        JSONB NOT NULL,                                           -- [{kind,label,evidence_ref?}] 9개
  status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  closed_at    TIMESTAMPTZ,
  CHECK (jsonb_typeof(cells) = 'array' AND jsonb_array_length(cells) = 9),
  CHECK (status = 'active' OR closed_at IS NOT NULL)
);
-- 같은 축제에서 진행 중인 판은 혼자 판 1인 1개, 동행 판 방 1개당 1개
CREATE UNIQUE INDEX uq_bingo_solo ON public.bingo_boards (festival_id, owner_id)
  WHERE room_id IS NULL AND status = 'active';
CREATE UNIQUE INDEX uq_bingo_room ON public.bingo_boards (festival_id, room_id)
  WHERE room_id IS NOT NULL AND status = 'active';
CREATE INDEX idx_bingo_boards_owner ON public.bingo_boards (owner_id, created_at);

CREATE TABLE public.bingo_marks (
  board_id    TEXT NOT NULL REFERENCES public.bingo_boards(board_id) ON DELETE CASCADE,
  cell_no     SMALLINT NOT NULL CHECK (cell_no BETWEEN 0 AND 8),
  marked_by   UUID REFERENCES public.users(user_id),                     -- 가운데 자동 체크는 NULL
  marked_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  near_venue  BOOLEAN,                                                   -- 확장: 반경 확인 결과만
  PRIMARY KEY (board_id, cell_no)                                        -- 같은 칸 동시 체크 → 한 건만
);
CREATE INDEX idx_bingo_marks_user_time ON public.bingo_marks (marked_by, marked_at);

-- 권한: 쓰기는 서버 코드가 noldaga_service로 권한을 확인한 뒤 한 트랜잭션에서 한다(동행 기능과 같은 방식).
-- noldaga_app은 본인 판 또는 참여 중인 동행 방의 판만 읽는다.
ALTER TABLE public.bingo_boards ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.bingo_marks ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.bingo_boards, public.bingo_marks TO noldaga_service;
GRANT SELECT ON public.bingo_boards, public.bingo_marks TO noldaga_app;
CREATE POLICY bingo_boards_party ON public.bingo_boards FOR SELECT TO noldaga_app
  USING (owner_id = public.app_current_user()
         OR (room_id IS NOT NULL AND public.app_room_joined_at(room_id) IS NOT NULL));
CREATE POLICY bingo_marks_party ON public.bingo_marks FOR SELECT TO noldaga_app
  USING (EXISTS (SELECT 1 FROM public.bingo_boards b WHERE b.board_id = bingo_marks.board_id));
