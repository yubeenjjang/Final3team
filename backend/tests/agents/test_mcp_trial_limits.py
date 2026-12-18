"""Trial limits never call a model, provider, or database."""

import pytest

from agents.mcp_tools.trial_limits import TrialLimits, TrialStopped


def ready():
    limits = TrialLimits("gpt-4o-mini")
    limits.reserve_model(preflight=True)
    limits.record_model(succeeded=True, input_tokens=10, output_tokens=8)
    return limits


@pytest.mark.parametrize("model", ["", " ", "other-model"])
def test_requires_planned_model(model):
    with pytest.raises(ValueError):
        TrialLimits(model)


def test_no_work_before_preflight():
    limits = TrialLimits("gpt-4o-mini")
    with pytest.raises(TrialStopped):
        limits.reserve_weather()
    assert limits.weather_attempts == 0


def test_failure_counts_attempt_and_prevents_retry():
    limits = TrialLimits("gpt-4o-mini")
    limits.reserve_model(preflight=True)
    with pytest.raises(TrialStopped):
        limits.record_model(succeeded=False)
    with pytest.raises(TrialStopped):
        limits.reserve_model(preflight=True)
    assert limits.model_attempts == 1 and not limits.preflight_ok


@pytest.mark.parametrize("usage", [None, -1, True, "10"])
def test_invalid_usage_stops_trial(usage):
    limits = ready()
    limits.reserve_model()
    with pytest.raises(TrialStopped):
        limits.record_model(succeeded=True, input_tokens=usage, output_tokens=1)
    assert limits.stopped


def test_six_model_requests_include_preflight():
    limits = ready()
    for _ in range(5):
        limits.reserve_model()
        limits.record_model(succeeded=True, input_tokens=100, output_tokens=10)
    with pytest.raises(TrialStopped):
        limits.reserve_model()
    assert limits.model_attempts == 6


def test_weather_limit_counts_reservations_not_successes():
    limits = ready()
    limits.reserve_weather()
    limits.reserve_weather()
    with pytest.raises(TrialStopped):
        limits.reserve_weather()
    assert limits.weather_attempts == 2


def test_unrecorded_usage_blocks_another_request():
    limits = ready()
    limits.reserve_model()
    with pytest.raises(TrialStopped):
        limits.reserve_model()
    assert limits.model_attempts == 2


def test_spend_is_recorded_before_stopping_future_calls():
    limits = ready()
    limits.reserve_model()
    with pytest.raises(TrialStopped, match="spend"):
        limits.record_model(succeeded=True, input_tokens=200_000, output_tokens=1)
    assert limits.input_tokens == 200_010
    with pytest.raises(TrialStopped):
        limits.reserve_model()
