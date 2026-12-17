"""Usage metadata and call caps with fixed responses, never live HTTP."""

import io
import json
from urllib.error import HTTPError

import pytest

from agents.healing_model import generate_diagnosis
from agents.healing_usage import HealingUsageRecorder, ModelCallLimitExceeded


def reply(*, usage=True):
    payload = {"status": "completed", "model": "test-model",
               "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({
                   "cause": "uncertain", "reason": "private answer marker", "evidence_refs": ["metric-test"],
               })}]}]}
    if usage:
        payload["usage"] = {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
    return io.BytesIO(json.dumps(payload).encode())


def context():
    return {"incident_id": "inc-test", "metric_id": "metric-test", "facts": {"private": "private prompt marker"}}


def test_existing_judge_keeps_output_and_records_only_metadata():
    recorder = HealingUsageRecorder(lambda *a, **k: reply(), clock=iter([10.0, 10.25]).__next__)
    result = generate_diagnosis(context(), api_key="example", model="test-model", urlopen=recorder)
    assert result["cause"] == "uncertain"
    summary = recorder.summary()
    assert summary["http_calls"] == 1 and summary["http_elapsed_seconds"] == 0.25
    assert summary["tokens"] == {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
    assert summary["cost_usd"] is None
    serialized = json.dumps(summary)
    for private in ("private prompt marker", "private answer marker", "Authorization", "example", "metric-test", "inc-test"):
        assert private not in serialized


def test_missing_usage_is_unknown_instead_of_zero():
    recorder = HealingUsageRecorder(lambda *a, **k: reply(usage=False))
    generate_diagnosis(context(), api_key="example", urlopen=recorder)
    assert all(value is None for value in recorder.summary()["tokens"].values())


def test_retry_is_counted_and_unknown_failed_usage_is_not_hidden(monkeypatch):
    calls = []
    def opener(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("private network error marker")
        return reply()
    monkeypatch.setattr("agents.healing_model.time.sleep", lambda _: None)
    recorder = HealingUsageRecorder(opener)
    assert generate_diagnosis(context(), api_key="example", urlopen=recorder)["cause"] == "uncertain"
    summary = recorder.summary()
    assert summary["http_calls"] == 2
    assert [row["status"] for row in summary["attempts"]] == ["transport_error", "response_received"]
    assert summary["tokens"]["total_tokens"] is None
    assert "private network error marker" not in json.dumps(summary)


def test_call_cap_stops_before_another_network_request():
    calls = []
    def opener(*a, **k):
        calls.append(1)
        return reply()
    recorder = HealingUsageRecorder(opener, max_calls=1)
    generate_diagnosis(context(), api_key="example", urlopen=recorder)
    with pytest.raises(ModelCallLimitExceeded):
        generate_diagnosis(context(), api_key="example", urlopen=recorder)
    assert len(calls) == 1 and recorder.summary()["http_calls"] == 1


def test_http_error_keeps_code_without_raw_url_or_error_text():
    def opener(*a, **k):
        raise HTTPError("https://example.org/private", 401, "private reason", {}, None)
    recorder = HealingUsageRecorder(opener)
    with pytest.raises(HTTPError):
        generate_diagnosis(context(), api_key="example", urlopen=recorder)
    summary = recorder.summary()
    assert summary["attempts"][0]["http_status"] == 401
    assert "private" not in json.dumps(summary)


def test_malformed_json_is_counted_and_still_rejected_by_existing_parser():
    recorder = HealingUsageRecorder(lambda *a, **k: io.BytesIO(b"not JSON"))
    with pytest.raises(ValueError):
        generate_diagnosis(context(), api_key="example", urlopen=recorder)
    assert recorder.summary()["attempts"][0]["status"] == "invalid_json"


@pytest.mark.parametrize("value", [True, -2, 0, 1.5])
def test_invalid_call_limits_are_rejected(value):
    with pytest.raises(ValueError):
        HealingUsageRecorder(lambda *a, **k: reply(), max_calls=value)
