"""The CLI's DB path with service identity and fake embeddings; no paid API."""

import json
import os

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from agents.rag import evaluate_safety_variants as evaluation
from .test_healing_postgres import healing_db

pytestmark = pytest.mark.db


def test_rag_evaluator_uses_service_role_and_only_temporary_table(healing_db, tmp_path, monkeypatch):
    from agents.rag import embedding, relevance
    from unittest.mock import Mock

    document, output = tmp_path / "sample.md", tmp_path / "output.json"
    document.write_text("## K04-06. 동행 안전\n격리 DB 시험용 자료\n", encoding="utf-8")
    url = make_url(os.environ["TEST_DB_URL"]).set(username="noldaga_service")
    monkeypatch.setenv("TEST_DB_URL", url.render_as_string(hide_password=False))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    monkeypatch.setattr("sys.argv", ["evaluate", "--document", str(document), "--output", str(output),
                                    "--live", "--isolated-db"])
    def fake_embed(texts, key):
        # Synthetic vectors exercise SQL and selection only, not retrieval quality.
        first, other = [1.0] + [0.0] * 1023, [0.0, 1.0] + [0.0] * 1022
        return [list(first) if i < 4 else list(other) for i in range(len(texts))], {"fixture": True}
    monkeypatch.setattr(embedding, "embed_texts", fake_embed)
    select = Mock(side_effect=AssertionError("no paid relevance call"))
    monkeypatch.setattr(relevance, "select_relevant_candidate", select)
    engine = healing_db[0]
    with engine.connect() as db:
        before = db.scalar(text("SELECT count(*) FROM rag_documents"))
    evaluation.main()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["db_role"] == "noldaga_service"
    assert len(report["results"]) == 5 and all(r["passed"] for r in report["results"])
    assert "fixture-only" not in output.read_text(encoding="utf-8")
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM rag_documents")) == before
        assert db.scalar(text("SELECT count(*) FROM pg_class WHERE relname='safety_eval'")) == 0
    select.assert_not_called()
