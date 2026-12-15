import json
from unittest.mock import Mock

import pytest

from agents import evaluate_server_metrics as evaluation


def test_default_preflight_does_not_start_runtime_or_record_environment_secrets(tmp_path, monkeypatch):
    output = tmp_path / "preflight.json"
    start = Mock(side_effect=AssertionError("must not run"))
    monkeypatch.setattr(evaluation, "execute", start)
    monkeypatch.setenv("OPENAI_API_KEY", "private-model-key")
    monkeypatch.setenv("DB_SERVICE_PASSWORD", "private-db-password")
    monkeypatch.setattr("sys.argv", ["evaluate", "--output", str(output)])
    evaluation.main()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["mode"] == "preflight" and "passed" not in report
    assert report["source_sha256"]["backend/agents/evaluate_server_metrics.py"]
    assert "private-" not in output.read_text(encoding="utf-8")
    start.assert_not_called()


def test_runtime_error_is_reported_without_exception_payload(tmp_path, monkeypatch):
    output = tmp_path / "error.json"
    monkeypatch.setattr(evaluation, "execute", Mock(side_effect=RuntimeError("private DSN and token")))
    monkeypatch.setattr("sys.argv", ["evaluate", "--execute", "--output", str(output)])
    with pytest.raises(SystemExit) as error:
        evaluation.main()
    assert error.value.code == 1
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["passed"] is False and report["error_type"] == "RuntimeError"
    assert "private DSN" not in output.read_text(encoding="utf-8")


def test_evaluation_app_factory_requires_explicit_fixture_mode(monkeypatch):
    monkeypatch.delenv("NOL_SERVER_METRICS_EVAL", raising=False)
    with pytest.raises(RuntimeError, match="evaluation-only"):
        evaluation.create_app()
