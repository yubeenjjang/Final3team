LOCK TABLE public.incident_agent_claims IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.incident_agent_claims) THEN
    RAISE EXCEPTION '036_incident_agent_claims: 보존해야 하는 사건 선점 기록이 있습니다';
  END IF;
END;
$$;
DROP TABLE public.incident_agent_claims;
