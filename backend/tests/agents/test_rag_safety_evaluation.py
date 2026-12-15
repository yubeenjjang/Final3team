import json
from unittest.mock import Mock

import pytest

from agents.rag import evaluate_safety_variants as evaluation


def arguments(tmp_path, monkeypatch, *extra):
    document, output = tmp_path / "sample.md", tmp_path / "result.json"
    document.write_text("## K04-06. 안전 안내\n시험 자료\n", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["evaluate", "--document", str(document), "--output", str(output), *extra])
    return output


@pytest.mark.parametrize("dsn", [
    "postgresql://noldaga_app:example@localhost/scratch",
    "postgresql://postgres:example@localhost/scratch",
    "sqlite:///scratch", "not a connection URL",
    "postgresql://noldaga_service:example@localhost/scratch?options=example",
])
def test_non_service_or_ambiguous_connections_are_rejected(dsn):
    with pytest.raises(ValueError) as caught:
        evaluation.evaluation_service_engine(dsn)
    assert "example" not in str(caught.value)


def test_shared_service_engine_receives_no_application_credentials(monkeypatch):
    from shared.db import connection
    create = Mock()
    monkeypatch.setattr(connection, "create_service_engine", create)
    evaluation.evaluation_service_engine("postgresql+psycopg://noldaga_service:example@localhost/scratch")
    settings = create.call_args.args[0]
    assert settings.credentials("service") == ("noldaga_service", "example")
    assert settings.user_username == settings.user_password == ""


def test_preflight_starts_neither_db_nor_paid_calls(tmp_path, monkeypatch):
    output = arguments(tmp_path, monkeypatch)
    create = Mock(side_effect=AssertionError("must not connect"))
    monkeypatch.setattr(evaluation, "evaluation_service_engine", create)
    evaluation.main()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["mode"] == "preflight" and report["chunks"] == 1
    assert report["case_ids"] == [case[0] for case in evaluation.CASES]
    create.assert_not_called()


@pytest.mark.parametrize("isolated,username", [(False, "noldaga_service"), (True, "noldaga_app")])
def test_live_invalid_configuration_stops_before_embedding(tmp_path, monkeypatch, isolated, username):
    from agents.rag import embedding
    arguments(tmp_path, monkeypatch, "--live", *(["--isolated-db"] if isolated else []))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("TEST_DB_URL", f"postgresql://{username}:example@localhost/scratch")
    embed = Mock(side_effect=AssertionError("must not call model"))
    monkeypatch.setattr(embedding, "embed_texts", embed)
    with pytest.raises(SystemExit) as caught:
        evaluation.main()
    assert caught.value.code == 2
    embed.assert_not_called()


def test_actual_role_is_checked_before_embedding_and_engine_is_closed(tmp_path, monkeypatch):
    from agents.rag import embedding
    arguments(tmp_path, monkeypatch, "--live", "--isolated-db")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("TEST_DB_URL", "postgresql://noldaga_service:example@localhost/scratch")
    engine = Mock()
    engine.begin.return_value.__enter__ = Mock(return_value=Mock(scalar=Mock(return_value="postgres")))
    engine.begin.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(evaluation, "evaluation_service_engine", lambda _: engine)
    embed = Mock(side_effect=AssertionError("must not call model"))
    monkeypatch.setattr(embedding, "embed_texts", embed)
    with pytest.raises(RuntimeError, match="service database role"):
        evaluation.main()
    embed.assert_not_called()
    engine.dispose.assert_called_once()
