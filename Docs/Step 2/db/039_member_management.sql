CREATE TABLE public.member_management_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.users(user_id),
    actor_id uuid NOT NULL REFERENCES public.users(user_id),
    action text NOT NULL CHECK (action IN ('role_changed', 'status_changed')),
    previous_value text NOT NULL,
    new_value text NOT NULL,
    reason text NOT NULL CHECK (char_length(btrim(reason)) BETWEEN 1 AND 300),
    report_id text REFERENCES public.reports(report_id),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp()
);

CREATE INDEX member_management_events_user_idx
    ON public.member_management_events (user_id, event_id DESC);
ALTER TABLE public.member_management_events ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON public.member_management_events TO noldaga_service;
