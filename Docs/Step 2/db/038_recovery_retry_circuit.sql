-- Register independently executed retry and circuit-breaker recovery actions.
ALTER TABLE public.recovery_plans
  DROP CONSTRAINT recovery_plans_action_check,
  ADD CONSTRAINT recovery_plans_action_check
    CHECK (action IN ('singleflight_enable', 'bounded_queue_adjust', 'valid_cache_serve', 'fallback_provider_switch', 'safe_degrade', 'rollback', 'bounded_retry', 'circuit_breaker'));

ALTER TABLE public.recovery_attempts
  DROP CONSTRAINT recovery_attempts_action_check,
  ADD CONSTRAINT recovery_attempts_action_check
    CHECK (action IN ('singleflight_enable', 'bounded_queue_adjust', 'valid_cache_serve', 'fallback_provider_switch', 'safe_degrade', 'rollback', 'bounded_retry', 'circuit_breaker'));
