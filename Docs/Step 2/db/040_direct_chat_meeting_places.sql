CREATE TABLE public.direct_chat_meeting_places (
    room_id text PRIMARY KEY REFERENCES public.chat_rooms(room_id) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 60),
    address text,
    lat double precision CHECK (lat BETWEEN 33 AND 39),
    lng double precision CHECK (lng BETWEEN 124 AND 132),
    guide text CHECK (char_length(guide) <= 300),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((lat IS NULL) = (lng IS NULL))
);

ALTER TABLE public.direct_chat_meeting_places ENABLE ROW LEVEL SECURITY;
GRANT SELECT ON public.direct_chat_meeting_places TO noldaga_app;
GRANT SELECT, INSERT, UPDATE ON public.direct_chat_meeting_places TO noldaga_service;

CREATE POLICY direct_chat_meeting_places_members
    ON public.direct_chat_meeting_places FOR SELECT TO noldaga_app
    USING (public.app_chat_can_read(room_id));
