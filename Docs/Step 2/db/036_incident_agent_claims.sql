CREATE TABLE public.incident_agent_claims (
  incident_id TEXT PRIMARY KEY REFERENCES public.incident_logs(incident_id),
  worker_id TEXT NOT NULL CHECK (char_length(worker_id) BETWEEN 1 AND 200),
  claim_token TEXT NOT NULL UNIQUE CHECK (claim_token ~ '^ict_[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
  fencing_seq BIGINT NOT NULL CHECK (fencing_seq >= 1),
  claimed_at TIMESTAMPTZ NOT NULL,
  lease_expires_at TIMESTAMPTZ NOT NULL CHECK (lease_expires_at > claimed_at),
  hold_until TIMESTAMPTZ NOT NULL CHECK (lease_expires_at <= hold_until),
  released_at TIMESTAMPTZ,
  release_reason TEXT,
  retry_not_before TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL
);

ALTER TABLE public.incident_agent_claims ENABLE ROW LEVEL SECURITY;
GRANT SELECT ON public.incident_agent_claims TO noldaga_app;
CREATE POLICY incident_agent_claims_select_operator ON public.incident_agent_claims
  FOR SELECT TO noldaga_app
  USING (EXISTS (
    SELECT 1 FROM public.profiles WHERE user_id = public.app_current_user()
      AND role IN ('operator','admin')
  ));
GRANT SELECT, INSERT, UPDATE (worker_id, claim_token, fencing_seq, claimed_at, lease_expires_at,
                             hold_until, released_at, release_reason, retry_not_before, updated_at)
  ON public.incident_agent_claims TO noldaga_service;
