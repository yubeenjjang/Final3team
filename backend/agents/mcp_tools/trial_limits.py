"""Fail-closed counters for the planned manual HTTP/MCP live comparison.

This helper performs no I/O and does not enable a live trial by itself. Reserve
before sending each request and record its usage before reserving another.
The spend threshold stops subsequent calls; it cannot undo an incurred charge.
"""

from decimal import Decimal


class TrialStopped(RuntimeError):
    pass


class TrialLimits:
    MODEL_LIMIT = 6
    WEATHER_LIMIT = 2
    SPEND_STOP_USD = Decimal("0.02")

    def __init__(self, model: str):
        if model.strip() != "gpt-4o-mini":
            raise ValueError("Trial requires explicit gpt-4o-mini")
        self.model_attempts = 0
        self.weather_attempts = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.preflight_ok = False
        self.stopped = False
        self._pending = False

    @property
    def estimated_usd(self) -> Decimal:
        # Published standard text-token rates; not an invoice or prepaid cap.
        return (Decimal(self.input_tokens) * Decimal("0.15")
                + Decimal(self.output_tokens) * Decimal("0.60")) / 1_000_000

    def _check(self):
        if self.stopped:
            raise TrialStopped("trial_stopped")

    def reserve_model(self, *, preflight: bool = False):
        self._check()
        if (self._pending or self.model_attempts >= self.MODEL_LIMIT
                or (preflight and self.model_attempts != 0)
                or (not preflight and not self.preflight_ok)
                or self.estimated_usd >= self.SPEND_STOP_USD):
            self.stopped = True
            raise TrialStopped("model_request_blocked")
        self.model_attempts += 1
        self._pending = True

    def record_model(self, *, succeeded: bool, input_tokens=None, output_tokens=None):
        self._check()
        if not self._pending:
            self.stopped = True
            raise TrialStopped("unexpected_model_result")
        self._pending = False
        counts = (input_tokens, output_tokens)
        if (not succeeded or any(type(n) is not int or n < 0 for n in counts)):
            self.stopped = True
            raise TrialStopped("model_failed_or_usage_missing")
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        if self.model_attempts == 1:
            self.preflight_ok = True
        if self.estimated_usd >= self.SPEND_STOP_USD:
            self.stopped = True
            raise TrialStopped("recorded_spend_threshold_reached")

    def reserve_weather(self):
        self._check()
        if not self.preflight_ok or self._pending or self.weather_attempts >= self.WEATHER_LIMIT:
            self.stopped = True
            raise TrialStopped("weather_request_blocked")
        self.weather_attempts += 1

