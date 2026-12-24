import io
import json
from urllib.request import Request

import pytest

from agents.healing.live_trial import BoundedModelTransport, TrialStopped


def req(**changes):
    payload = {"model": "gpt-4o-mini", "store": False, "input": "fixture", "max_output_tokens": 16}
    payload.update(changes)
    return Request("https://api.openai.com/v1/responses", data=json.dumps(payload).encode())


def success(request, **kwargs):
    return io.BytesIO(json.dumps({"status": "completed", "model": "gpt-4o-mini-2024-07-18",
                                 "usage": {"input_tokens": 10, "output_tokens": 2}}).encode())


def test_total_limit_counts_preflight_and_all_attempts(tmp_path):
    transport = BoundedModelTransport(tmp_path / "ledger.json", opener=success)
    for _ in range(10):
        transport(req())
    with pytest.raises(TrialStopped, match="call_limit"):
        transport(req())
    assert len(transport.calls) == 10
    assert transport.calls[0]["stage"] == "preflight"


def test_budget_reserved_before_network(tmp_path):
    calls = []
    transport = BoundedModelTransport(tmp_path / "ledger.json", opener=lambda *a, **k: calls.append(1))
    with pytest.raises(TrialStopped, match="budget_reservation_limit"):
        transport(req(input="x" * 150_000))
    assert not calls and not transport.calls


def test_restart_retains_calls_and_cost(tmp_path):
    path = tmp_path / "ledger.json"
    first = BoundedModelTransport(path, opener=success)
    for _ in range(9):
        first(req())
    second = BoundedModelTransport(path, opener=success)
    assert second.reserved_usd == first.reserved_usd
    second(req())
    with pytest.raises(TrialStopped, match="call_limit"):
        second(req())
    assert len(second.calls) == 10


def test_failure_aborts_without_retry_or_secret_output(tmp_path):
    def fail(*args, **kwargs):
        raise TimeoutError("SECRET fixture that must not enter the ledger")
    path = tmp_path / "ledger.json"
    transport = BoundedModelTransport(path, opener=fail)
    with pytest.raises(TrialStopped, match="model_transport_error"):
        transport(req())
    with pytest.raises(TrialStopped):
        transport(req())
    assert len(transport.calls) == 1 and transport.reserved_usd > 0
    assert "SECRET" not in path.read_text()
    assert not issubclass(TrialStopped, Exception)


@pytest.mark.parametrize("changes", [{"model": "other"}, {"store": True}, {"max_output_tokens": 351}])
def test_wrong_model_or_storage_rejected(tmp_path, changes):
    transport = BoundedModelTransport(tmp_path / "ledger.json", opener=success)
    with pytest.raises(TrialStopped):
        transport(req(**changes))
    assert not transport.calls


def test_unknown_usage_keeps_reservation_and_stops(tmp_path):
    transport = BoundedModelTransport(tmp_path / "ledger.json", opener=lambda *a, **k: io.BytesIO(b'{}'))
    with pytest.raises(TrialStopped, match="missing_usage"):
        transport(req())
    assert len(transport.calls) == 1 and transport.reserved_usd > 0
