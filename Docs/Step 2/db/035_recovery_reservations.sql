-- 034 적용 후. 008의 복구 시도 트리거나 기존 비교군 제약은 그대로 둔다.
ALTER TABLE public.recovery_plans
  ADD COLUMN request_body_hash TEXT CHECK (request_body_hash ~ '^[0-9a-f]{64}$'),
  ADD COLUMN submitted_by UUID,
  ADD COLUMN request_id TEXT,
  ADD COLUMN policy_version TEXT;

-- 신설 경로는 지표의 사건 소속을 명시한다. 기존 행은 미연결 상태로 유지한다.
ALTER TABLE public.route_query_metrics
  ADD COLUMN incident_id TEXT REFERENCES public.incident_logs(incident_id);
CREATE INDEX idx_route_query_metrics_incident_window
  ON public.route_query_metrics (incident_id, window_at) WHERE incident_id IS NOT NULL;

CREATE TABLE public.recovery_reservations (
  attempt_id TEXT PRIMARY KEY CHECK (attempt_id ~ '^ra_[0-9A-Za-z]{6,26}$'),
  plan_id TEXT NOT NULL UNIQUE REFERENCES public.recovery_plans(plan_id),
  incident_id TEXT NOT NULL REFERENCES public.incident_logs(incident_id),
  status TEXT NOT NULL DEFAULT 'reserved'
    CHECK (status IN ('reserved','claimed','applied','failed','cancelled')),
  reserved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  claimed_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  CHECK (status <> 'reserved' OR claimed_at IS NULL),
  CHECK (status NOT IN ('claimed','applied','failed') OR claimed_at IS NOT NULL),
  CHECK ((completed_at IS NULL) = (status IN ('reserved','claimed'))),
  CHECK (claimed_at IS NULL OR claimed_at >= reserved_at),
  CHECK (completed_at IS NULL OR completed_at >= COALESCE(claimed_at, reserved_at))
);
CREATE UNIQUE INDEX idx_recovery_reservations_pending_incident
  ON public.recovery_reservations (incident_id) WHERE status IN ('reserved','claimed');
CREATE INDEX idx_recovery_reservations_incident ON public.recovery_reservations (incident_id);

ALTER TABLE public.recovery_reservations ENABLE ROW LEVEL SECURITY;
GRANT SELECT ON public.recovery_reservations TO noldaga_app;
CREATE POLICY recovery_reservations_select_operator ON public.recovery_reservations
  FOR SELECT TO noldaga_app
  USING (EXISTS (
    SELECT 1 FROM public.profiles WHERE user_id = public.app_current_user()
      AND role IN ('operator','admin')
  ));
GRANT SELECT, INSERT, UPDATE (status, claimed_at, completed_at)
  ON public.recovery_reservations TO noldaga_service;
