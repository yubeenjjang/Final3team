-- 검사와 변경 사이에 새 값이 저장되지 않도록 같은 트랜잭션 안에서 잠근다.
LOCK TABLE public.recovery_plans, public.route_query_metrics, public.recovery_reservations
  IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.recovery_reservations)
     OR EXISTS (SELECT 1 FROM public.route_query_metrics WHERE incident_id IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.recovery_plans WHERE request_body_hash IS NOT NULL
                OR submitted_by IS NOT NULL OR request_id IS NOT NULL OR policy_version IS NOT NULL)
  THEN
    RAISE EXCEPTION '035_recovery_reservations: 보존해야 하는 복구 기록이 있습니다';
  END IF;
END;
$$;
DROP TABLE public.recovery_reservations;
DROP INDEX public.idx_route_query_metrics_incident_window;
ALTER TABLE public.route_query_metrics DROP COLUMN incident_id;
ALTER TABLE public.recovery_plans
  DROP COLUMN policy_version,
  DROP COLUMN request_id,
  DROP COLUMN submitted_by,
  DROP COLUMN request_body_hash;
