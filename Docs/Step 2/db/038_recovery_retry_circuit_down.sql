-- Restoring the original constraints requires resolving records that use the new actions first.
ALTER TABLE public.recovery_plans
  DROP CONSTRAINT recovery_plans_action_check,
  ADD CONSTRAINT recovery_plans_action_check
    CHECK (action IN ('singleflight_enable', 'bounded_queue_adjust', 'valid_cache_serve', 'fallback_provider_switch', 'safe_degrade', 'rollback'));

ALTER TABLE public.recovery_attempts
  DROP CONSTRAINT recovery_attempts_action_check,
  ADD CONSTRAINT recovery_attempts_action_check
    CHECK (action IN ('singleflight_enable', 'bounded_queue_adjust', 'valid_cache_serve', 'fallback_provider_switch', 'safe_degrade', 'rollback'));
